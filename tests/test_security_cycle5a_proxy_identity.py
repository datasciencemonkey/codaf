"""TDD tests for Issue #36: CachedJwksVerifier, fail-closed peer startup, and DAB env."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi import FastAPI, Request

from codaf.app import create_main_app
from codaf.auth.jwks import CachedJwksVerifier
from codaf.auth.middleware import TrustBoundaryMiddleware
from codaf.auth.peer import PeerPolicyMiddleware
from codaf.config import ConfigurationError, load_settings
from codaf.protocols import InMemoryWebAuthnStore

REPO_ROOT = Path(__file__).resolve().parents[1]


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_b64u(n: int, length: int | None = None) -> str:
    size = length if length is not None else max(1, (n.bit_length() + 7) // 8)
    return _b64u(n.to_bytes(size, "big"))


def _make_rs256_jwk_and_jwt(
    *,
    kid: str,
    claims: dict[str, Any],
) -> tuple[dict[str, Any], str, rsa.RSAPrivateKey]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = priv.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _int_b64u(pub_nums.n),
        "e": _int_b64u(pub_nums.e),
    }
    return jwk, _rs256_jwt(priv, kid=kid, claims=claims), priv


def _rs256_jwt(priv: rsa.RSAPrivateKey, *, kid: str, claims: dict[str, Any]) -> str:
    hdr = _b64u(json.dumps({"alg": "RS256", "typ": "JWT", "kid": kid}).encode("utf-8"))
    pld = _b64u(json.dumps(claims).encode("utf-8"))
    signing_input = f"{hdr}.{pld}".encode("ascii")
    sig = priv.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{hdr}.{pld}.{_b64u(sig)}"


def _make_es256_jwk_and_jwt(
    *,
    kid: str,
    claims: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_nums = priv.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "crv": "P-256",
        "kid": kid,
        "use": "sig",
        "alg": "ES256",
        "x": _int_b64u(pub_nums.x, 32),
        "y": _int_b64u(pub_nums.y, 32),
    }
    hdr = _b64u(json.dumps({"alg": "ES256", "typ": "JWT", "kid": kid}).encode("utf-8"))
    pld = _b64u(json.dumps(claims).encode("utf-8"))
    signing_input = f"{hdr}.{pld}".encode("ascii")
    der_sig = priv.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return jwk, f"{hdr}.{pld}.{_b64u(raw_sig)}"


async def test_cached_jwks_verifier_validates_rs256_es256_claims_and_rotates_kid() -> None:
    now = 1_700_000_000.0
    base_claims = {
        "sub": "uid-42",
        "iss": "https://ws.cloud.databricks.com/oidc",
        "aud": "codaf-app",
        "exp": int(now + 300),
        "iat": int(now - 5),
    }
    jwk1, jwt1, priv1 = _make_rs256_jwk_and_jwt(kid="kid-1", claims=base_claims)
    # Validly signed by a trusted key, for another subject
    other_sub_jwt = _rs256_jwt(priv1, kid="kid-1", claims={**base_claims, "sub": "attacker"})
    jwk2, jwt2 = _make_es256_jwk_and_jwt(kid="kid-2", claims=base_claims)
    _, wrong_sub_jwt = _make_es256_jwk_and_jwt(
        kid="kid-2", claims={**base_claims, "sub": "attacker"}
    )
    _, expired_jwt = _make_es256_jwk_and_jwt(
        kid="kid-2", claims={**base_claims, "exp": int(now - 120)}
    )
    _, wrong_iss_jwt = _make_es256_jwk_and_jwt(
        kid="kid-2", claims={**base_claims, "iss": "https://evil.example"}
    )
    _, wrong_aud_jwt = _make_es256_jwk_and_jwt(
        kid="kid-2", claims={**base_claims, "aud": "other-app"}
    )

    jwks_fetches = 0
    active_keys = [jwk1]

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal jwks_fetches
        jwks_fetches += 1
        return httpx.Response(200, json={"keys": list(active_keys)})

    verifier = CachedJwksVerifier(
        jwks_url="https://ws.cloud.databricks.com/oidc/v1/keys",
        expected_sub="uid-42",
        expected_iss="https://ws.cloud.databricks.com/oidc",
        expected_aud="codaf-app",
        transport=httpx.MockTransport(handler),
        clock=lambda: now,
    )

    # First RS256 check fetches JWKS once and caches it; a pass returns the verified claims
    assert await verifier(jwt1) == base_claims
    assert await verifier(jwt1) is not None
    assert jwks_fetches == 1

    # Tampered payload fails closed
    hdr, pld, sig = jwt1.split(".")
    assert await verifier(f"{hdr}.{pld}x.{sig}") is None

    # Key rotation: unknown kid triggers refresh and accepts ES256 jwt2
    active_keys.append(jwk2)
    assert await verifier(jwt2) is not None
    assert jwks_fetches == 2

    # Claim mismatches & expiry all fail closed
    assert await verifier(wrong_sub_jwt) is None
    assert await verifier(other_sub_jwt) is None
    assert await verifier(expired_jwt) is None
    assert await verifier(wrong_iss_jwt) is None
    assert await verifier(wrong_aud_jwt) is None
    assert await verifier("not.a.valid.jwt") is None

    # #189: without expected_sub every claim but `sub` is checked; the caller compares `sub`
    # with the bound owner (codaf.auth.install_owner)
    any_sub = CachedJwksVerifier(
        jwks_url="https://ws.cloud.databricks.com/oidc/v1/keys",
        expected_iss="https://ws.cloud.databricks.com/oidc",
        expected_aud="codaf-app",
        transport=httpx.MockTransport(handler),
        clock=lambda: now,
    )
    assert (await any_sub(other_sub_jwt) or {}).get("sub") == "attacker"
    assert await any_sub(wrong_aud_jwt) is None


async def test_duplicate_forwarded_headers_rejected_with_400() -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "uid-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
        }
    )
    app = FastAPI()

    @app.get("/api/me")
    async def me(request: Request):
        return {"owner": request.scope["state"]["owner_user"]}

    app.add_middleware(TrustBoundaryMiddleware, settings=settings)

    async def _raw_call(raw_headers: list[tuple[bytes, bytes]]) -> int:
        status_holder: list[int] = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": "/api/me",
            "raw_path": b"/api/me",
            "query_string": b"",
            "headers": raw_headers,
            "client": ("203.0.113.10", 44444),
            "server": ("codaf.cloud.databricksapps.com", 443),
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            if msg["type"] == "http.response.start":
                status_holder.append(int(msg["status"]))

        await app(scope, receive, send)
        return status_holder[0]

    # Duplicate X-Forwarded-User header pairs rejected with 400
    st1 = await _raw_call(
        [(b"x-forwarded-user", b"attacker"), (b"x-forwarded-user", b"uid-42")]
    )
    assert st1 == 400

    # Comma-stuffed X-Forwarded-User rejected with 400
    st2 = await _raw_call([(b"x-forwarded-user", b"attacker, uid-42")])
    assert st2 == 400

    # Duplicate X-Forwarded-Access-Token rejected with 400
    st3 = await _raw_call(
        [
            (b"x-forwarded-user", b"uid-42"),
            (b"x-forwarded-access-token", b"tok1"),
            (b"x-forwarded-access-token", b"tok2"),
        ]
    )
    assert st3 == 400

    # Single clean header succeeds
    st4 = await _raw_call([(b"x-forwarded-user", b"uid-42")])
    assert st4 == 200


def test_peer_policy_reject_local_fails_startup_if_local_ips_empty() -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "uid-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "reject_local",
        }
    )
    with pytest.raises(ConfigurationError, match="local"):
        PeerPolicyMiddleware(FastAPI(), settings=settings, local_ips=frozenset())


def test_databricks_apps_prod_requires_jwks_url_and_wires_verifier() -> None:
    # In Databricks Apps production runtime, missing CODAF_JWKS_URL fails closed
    with pytest.raises(ConfigurationError, match="CODAF_JWKS_URL"):
        load_settings(
            {
                "DATABRICKS_APP_NAME": "codaf",
                "DATABRICKS_APP_PORT": "8000",
                "CODAF_OWNER_USER": "uid-42",
                "CODAF_APP_HOST": "codaf-123.cloud.databricksapps.com",
            }
        )

    # Marketplace forbids CODAF_ALLOW_UNVERIFIED_PROXY escape hatch (B2)
    with pytest.raises(ConfigurationError, match="CODAF_ALLOW_UNVERIFIED_PROXY"):
        load_settings(
            {
                "DATABRICKS_APP_NAME": "codaf",
                "DATABRICKS_APP_PORT": "8000",
                "CODAF_BUILD_VARIANT": "marketplace",
                "CODAF_OWNER_USER": "uid-42",
                "CODAF_APP_HOST": "codaf-123.cloud.databricksapps.com",
                "CODAF_ALLOW_UNVERIFIED_PROXY": "true",
            }
        )

    # CODAF_JWKS_URL without ISSUER and AUDIENCE fails closed (B2)
    with pytest.raises(ConfigurationError, match="CODAF_JWKS_ISSUER"):
        load_settings(
            {
                "DATABRICKS_APP_NAME": "codaf",
                "DATABRICKS_APP_PORT": "8000",
                "CODAF_OWNER_USER": "uid-42",
                "CODAF_APP_HOST": "codaf-123.cloud.databricksapps.com",
                "CODAF_JWKS_URL": "https://ws.cloud.databricks.com/oidc/v1/keys",
            }
        )

    # With CODAF_JWKS_URL + ISSUER + AUDIENCE set, create_main_app auto-wires CachedJwksVerifier
    cfg = load_settings(
        {
            "DATABRICKS_APP_NAME": "codaf",
            "DATABRICKS_APP_PORT": "8000",
            "CODAF_OWNER_USER": "uid-42",
            "CODAF_APP_HOST": "codaf-123.cloud.databricksapps.com",
            "CODAF_JWKS_URL": "https://ws.cloud.databricks.com/oidc/v1/keys",
            "CODAF_JWKS_ISSUER": "https://ws.cloud.databricks.com/oidc",
            "CODAF_JWKS_AUDIENCE": "codaf",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
        }
    )
    app = create_main_app(settings=cfg, webauthn_store=InMemoryWebAuthnStore())
    assert app.state.jwks_verifier is not None
    assert isinstance(app.state.jwks_verifier, CachedJwksVerifier)
    assert app.state.jwks_verifier.expected_iss == "https://ws.cloud.databricks.com/oidc"
    assert app.state.jwks_verifier.expected_aud == "codaf"


def test_pyproject_has_psutil_runtime_dep_and_dab_plumbs_immutable_owner_and_host() -> None:
    import tomllib

    parsed = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = parsed["project"]["dependencies"]
    assert any(d.startswith("psutil") for d in deps)
    assert any("psycopg-pool>=3.3" in d for d in deps)

    dab = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text(encoding="utf-8"))
    owner_var = dab["variables"]["owner_user"]["default"]
    assert "userName" not in str(owner_var), "owner_user must bind immutable ID, not mutable email"
    assert "id" in str(owner_var)
    assert "app_host" in dab["variables"]

    # Verify DAB resources.apps.codaf_app.config.env wires ${var.*} and JWKS vars (B1 + B2)
    dab_env = {
        item["name"]: item.get("value") or item.get("value_from")
        for item in dab["resources"]["apps"]["codaf_app"]["config"]["env"]
    }
    assert dab_env["CODAF_OWNER_USER"] == "${var.owner_user}"
    assert dab_env["CODAF_APP_HOST"] == "${var.app_host}"
    assert dab_env["CODAF_JWKS_URL"] == "auto"
    assert dab_env["CODAF_JWKS_ISSUER"] == "auto"
    assert dab_env["CODAF_JWKS_AUDIENCE"] == "${var.jwks_audience}"

    # Verify app.yaml contains NO unexpanded literal ${...} strings (B1)
    app_yaml_raw = (REPO_ROOT / "app.yaml").read_text(encoding="utf-8")
    assert "${" not in app_yaml_raw
