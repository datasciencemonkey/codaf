"""TDD tests for live 9cefok platform alignment (OIDC JWKS discovery, APP_URL & scopes)."""

from __future__ import annotations

import base64
import json

import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from codaf.auth.databricks_oidc import validate_oauth_client_and_scopes
from codaf.auth.jwks import CachedJwksVerifier
from codaf.config import load_settings
from codaf.db.lakebase import LakebaseOAuthCredentialProvider


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


async def test_cached_jwks_verifier_resolves_oidc_discovery_regional_jwks_uri() -> None:
    """Verified on 9cefok: OIDC discovery resolves regional jwks_uri (nvirginia.cloud...)."""
    now = 1_700_000_000.0
    priv = ec.generate_private_key(ec.SECP256R1())
    nums = priv.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "crv": "P-256",
        "kid": "regional-kid-1",
        "alg": "ES256",
        "x": _b64u(nums.x.to_bytes(32, "big")),
        "y": _b64u(nums.y.to_bytes(32, "big")),
    }
    hdr = _b64u(json.dumps({"alg": "ES256", "typ": "JWT", "kid": "regional-kid-1"}).encode())
    pld = _b64u(
        json.dumps(
            {
                "sub": "5584783103064141",
                "iss": "https://ws.cloud.databricks.com/oidc",
                "aud": "codaf",
                "exp": int(now + 300),
            }
        ).encode()
    )
    der_sig = priv.sign(f"{hdr}.{pld}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    jwt_tok = f"{hdr}.{pld}.{_b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"

    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        seen_urls.append(url)
        if url.endswith("/.well-known/oauth-authorization-server"):
            return httpx.Response(
                200,
                json={
                    "issuer": "https://ws.cloud.databricks.com/oidc",
                    "jwks_uri": "https://nvirginia.cloud.databricks.com/oidc/jwks.json",
                },
            )
        if url == "https://nvirginia.cloud.databricks.com/oidc/jwks.json":
            return httpx.Response(200, json={"keys": [jwk]})
        return httpx.Response(404)

    verifier = CachedJwksVerifier(
        jwks_url="https://ws.cloud.databricks.com/oidc/.well-known/oauth-authorization-server",
        expected_sub="5584783103064141",
        expected_iss="https://ws.cloud.databricks.com/oidc",
        expected_aud="codaf",
        transport=httpx.MockTransport(handler),
        clock=lambda: now,
    )
    assert await verifier(jwt_tok) is True
    assert seen_urls == [
        "https://ws.cloud.databricks.com/oidc/.well-known/oauth-authorization-server",
        "https://nvirginia.cloud.databricks.com/oidc/jwks.json",
    ]


def test_databricks_app_url_fallback_and_verified_live_oauth_scopes() -> None:
    cfg = load_settings(
        {
            "DATABRICKS_HOST": "ws.cloud.databricks.com",
            "DATABRICKS_APP_NAME": "codaf",
            "DATABRICKS_APP_PORT": "8000",
            "DATABRICKS_APP_URL": "https://codaf-7474645105283837.aws.databricksapps.com",
            "CODAF_APP_HOST": "auto",
            "CODAF_OWNER_USER": "5584783103064141",
            "CODAF_JWKS_URL": "auto",
            "CODAF_JWKS_ISSUER": "auto",
            "CODAF_JWKS_AUDIENCE": "auto",
            "CODAF_JWKS_SUBJECT": "owner@databricks.com",
        }
    )
    assert cfg.owner_user == "5584783103064141@7474645105283837"
    assert cfg.app_host == "codaf-7474645105283837.aws.databricksapps.com"
    assert cfg.jwks_url == "https://ws.cloud.databricks.com/oidc/.well-known/oauth-authorization-server"
    assert cfg.jwks_issuer == "https://ws.cloud.databricks.com/oidc"
    assert cfg.jwks_audience == "7474645105283837"
    assert cfg.jwks_subject == "owner@databricks.com"
    assert cfg.allowed_origins == ("https://codaf-7474645105283837.aws.databricksapps.com",)

    cid, scopes = validate_oauth_client_and_scopes(
        "codaf-custom-app", "model-serving ai-gateway genie sandbox files offline_access"
    )
    assert cid == "codaf-custom-app"
    assert "sandbox" in scopes and "ai-gateway" in scopes

    prov = LakebaseOAuthCredentialProvider(
        workspace_host="https://ws.cloud.databricks.com",
        client_id="sp-id",
        client_secret="sp-sec",
    )
    assert prov._scope == "postgres"


async def test_lakebase_autoscaling_credential_exchange_via_postgres_credentials_api() -> None:
    """Verified on 9cefok: Autoscaling exchanges SP token at /api/2.0/postgres/credentials."""
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        calls.append(url)
        if url.endswith("/oidc/v1/token"):
            return httpx.Response(200, json={"access_token": "sp-bearer", "expires_in": 3600})
        if url.endswith("/api/2.0/postgres/credentials"):
            assert req.headers.get("Authorization") == "Bearer sp-bearer"
            assert json.loads(req.content.decode()) == {
                "endpoint": "projects/codaf-db/branches/production/endpoints/primary"
            }
            return httpx.Response(200, json={"token": "pg-jwt-short-lived"})
        return httpx.Response(404)

    prov = LakebaseOAuthCredentialProvider(
        workspace_host="ws.cloud.databricks.com",  # bare hostname injected by Databricks Apps
        client_id="sp-id",
        client_secret="sp-sec",
        endpoint="projects/codaf-db/branches/production/endpoints/primary",
        transport=httpx.MockTransport(handler),
    )
    pw = await prov.get_password()
    assert pw == "pg-jwt-short-lived"
    assert calls == [
        "https://ws.cloud.databricks.com/oidc/v1/token",
        "https://ws.cloud.databricks.com/api/2.0/postgres/credentials",
    ]


def test_grant_app_sp_only_sql_accepts_digit_leading_uuid_sp_role() -> None:
    """Verified on 9cefok: Databricks App SP Postgres roles are UUIDs (often digit-leading)."""
    from codaf.db.migrations import grant_app_sp_only_sql

    sql = grant_app_sp_only_sql("8ec8d4fe-66d5-4d91-a816-8cf36232e68a")
    assert '"8ec8d4fe-66d5-4d91-a816-8cf36232e68a"' in sql
