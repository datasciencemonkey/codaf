"""TDD tests for Issue #38: WebAuthn attestation ceremony, setup-code lockout, opaque GH flow."""

from __future__ import annotations

import base64
import hashlib
import json
import struct

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from codaf.app import create_main_app
from codaf.auth.cbor import cbor_encode
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.github.vault import GitHubAuthError, GitHubTokenVault
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore

BASE_URL = "https://codaf.cloud.databricksapps.com"


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_attestation_ceremony(
    priv: ec.EllipticCurvePrivateKey,
    *,
    cred_id_bytes: bytes,
    challenge: str,
    rp_id: str = "codaf.cloud.databricksapps.com",
    origin: str = BASE_URL,
    flags: int = 0x45,  # UP (0x01) | UV (0x04) | AT (0x40)
    sign_count: int = 0,
    alg: int = -7,
) -> tuple[str, str]:
    nums = priv.public_key().public_numbers()
    cose_key = cbor_encode(
        {
            1: 2,  # kty: EC2
            3: alg,  # alg: ES256 (-7)
            -1: 1,  # crv: P-256
            -2: nums.x.to_bytes(32, "big"),
            -3: nums.y.to_bytes(32, "big"),
        }
    )
    rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    aaguid = b"\x00" * 16
    auth_data = (
        rp_hash
        + bytes([flags])
        + struct.pack(">I", sign_count)
        + aaguid
        + struct.pack(">H", len(cred_id_bytes))
        + cred_id_bytes
        + cose_key
    )
    att_obj = cbor_encode({"fmt": "none", "attStmt": {}, "authData": auth_data})
    client_data = json.dumps(
        {"type": "webauthn.create", "challenge": challenge, "origin": origin}
    ).encode("utf-8")
    return _b64u(client_data), _b64u(att_obj)


def _sign_assertion(
    priv: ec.EllipticCurvePrivateKey,
    *,
    cred_id: str,
    challenge: str,
    rp_id: str = "codaf.cloud.databricksapps.com",
    origin: str = BASE_URL,
) -> dict[str, str]:
    client_data = json.dumps(
        {"type": "webauthn.get", "challenge": challenge, "origin": origin}
    ).encode("utf-8")
    rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    auth_data = rp_hash + bytes([0x05]) + struct.pack(">I", 0)
    sig = priv.sign(auth_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256()))
    return {
        "credential_id": cred_id,
        "client_data_json": _b64u(client_data),
        "authenticator_data": _b64u(auth_data),
        "signature": _b64u(sig),
    }


async def test_webauthn_register_verifies_attestation_rejects_raw_pem_and_enforces_setup_code(
) -> None:
    # Missing setup code in prod fails closed on first enrollment
    no_code_settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
        }
    )
    app_no_code = create_main_app(
        settings=no_code_settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    csrf0 = issue_csrf_token(no_code_settings.csrf_secret, "owner-42")
    hdr0 = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf0}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_no_code, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        opt = await client.post("/api/auth/webauthn/register/options", headers=hdr0)
        assert opt.status_code == 200
        priv = ec.generate_private_key(ec.SECP256R1())
        cdj, att = _make_attestation_ceremony(
            priv, cred_id_bytes=b"cred-1", challenge=opt.json()["challenge"]
        )
        r_no_code = await client.post(
            "/api/auth/webauthn/register",
            json={"client_data_json": cdj, "attestation_object": att},
            headers=hdr0,
        )
        assert r_no_code.status_code == 403
        assert "setup code" in r_no_code.json()["detail"].lower()

    # With setup code configured: reject raw PEM, reject bad flags, enforce lockout, single-use
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
            "CODAF_WEBAUTHN_SETUP_CODE": "one-time-boot-77",
        }
    )
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    hdrs = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        # 1. Raw PEM payload MUST be rejected (422)
        raw_pem_resp = await client.post(
            "/api/auth/webauthn/register",
            json={
                "credential_id": "raw-1",
                "public_key_pem": "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----",
                "setup_code": "one-time-boot-77",
            },
            headers=hdrs,
        )
        assert raw_pem_resp.status_code == 422

        # 2. Missing UV bit in attestationObject rejected
        priv1 = ec.generate_private_key(ec.SECP256R1())
        ch_uv = (await client.post("/api/auth/webauthn/register/options", headers=hdrs)).json()[
            "challenge"
        ]
        cdj_no_uv, att_no_uv = _make_attestation_ceremony(
            priv1, cred_id_bytes=b"cred-uv", challenge=ch_uv, flags=0x41
        )
        r_no_uv = await client.post(
            "/api/auth/webauthn/register",
            json={
                "client_data_json": cdj_no_uv,
                "attestation_object": att_no_uv,
                "setup_code": "one-time-boot-77",
            },
            headers=hdrs,
        )
        assert r_no_uv.status_code == 403

        # 3. Valid attestation ceremony with setup code succeeds & extracts cred_id + ES256 key
        ch1 = (await client.post("/api/auth/webauthn/register/options", headers=hdrs)).json()[
            "challenge"
        ]
        cdj1, att1 = _make_attestation_ceremony(
            priv1, cred_id_bytes=b"cred-primary-1", challenge=ch1
        )
        r_ok = await client.post(
            "/api/auth/webauthn/register",
            json={
                "client_data_json": cdj1,
                "attestation_object": att1,
                "setup_code": "one-time-boot-77",
            },
            headers=hdrs,
        )
        assert r_ok.status_code == 200
        cred1_id = r_ok.json()["credential_id"]
        assert cred1_id == _b64u(b"cred-primary-1")

        # 4. Enroll second credential via step-up assertion from cred1
        priv2 = ec.generate_private_key(ec.SECP256R1())
        ch2 = (await client.post("/api/auth/webauthn/register/options", headers=hdrs)).json()[
            "challenge"
        ]
        cdj2, att2 = _make_attestation_ceremony(
            priv2, cred_id_bytes=b"cred-backup-2", challenge=ch2
        )
        # Step-up challenge bound to POST /api/auth/webauthn/register with body hash of payload
        # (Use step_up_assertion verified against empty or exact register body — via header!)
        reg2_body = json.dumps({"client_data_json": cdj2, "attestation_object": att2}).encode()
        step_ch = (
            await client.post(
                "/api/auth/webauthn/challenge",
                json={
                    "method": "POST",
                    "path_with_query": "/api/auth/webauthn/register",
                    "body_sha256": hashlib.sha256(reg2_body).hexdigest(),
                },
                headers=hdrs,
            )
        ).json()["challenge"]
        wa_hdr = _b64u(
            json.dumps(
                _sign_assertion(priv1, cred_id=cred1_id, challenge=step_ch)
            ).encode("utf-8")
        )
        r_ok2 = await client.post(
            "/api/auth/webauthn/register",
            content=reg2_body,
            headers={**hdrs, "Content-Type": "application/json", "X-CoDAF-WebAuthn": wa_hdr},
        )
        assert r_ok2.status_code == 200
        cred2_id = r_ok2.json()["credential_id"]

        # 5. Revoke cred2: WITHOUT WebAuthn step-up -> 403
        r_del_no_wa = await client.delete(
            f"/api/auth/webauthn/credentials/{cred2_id}", headers=hdrs
        )
        assert r_del_no_wa.status_code == 403

        # 6. Revoke cred2 WITH WebAuthn step-up -> 200
        del_path = f"/api/auth/webauthn/credentials/{cred2_id}"
        del_ch = (
            await client.post(
                "/api/auth/webauthn/challenge",
                json={
                    "method": "DELETE",
                    "path_with_query": del_path,
                    "body_sha256": hashlib.sha256(b"").hexdigest(),
                },
                headers=hdrs,
            )
        ).json()["challenge"]
        del_wa = _b64u(
            json.dumps(_sign_assertion(priv1, cred_id=cred1_id, challenge=del_ch)).encode("utf-8")
        )
        r_del_ok = await client.delete(del_path, headers={**hdrs, "X-CoDAF-WebAuthn": del_wa})
        assert r_del_ok.status_code == 200
        assert r_del_ok.json()["deleted"] is True

        # 7. Refuses revoking the sole remaining passkey (409)
        del1_path = f"/api/auth/webauthn/credentials/{cred1_id}"
        del1_ch = (
            await client.post(
                "/api/auth/webauthn/challenge",
                json={
                    "method": "DELETE",
                    "path_with_query": del1_path,
                    "body_sha256": hashlib.sha256(b"").hexdigest(),
                },
                headers=hdrs,
            )
        ).json()["challenge"]
        del1_wa = _b64u(
            json.dumps(_sign_assertion(priv1, cred_id=cred1_id, challenge=del1_ch)).encode("utf-8")
        )
        r_del_last = await client.delete(del1_path, headers={**hdrs, "X-CoDAF-WebAuthn": del1_wa})
        assert r_del_last.status_code == 409


async def test_setup_code_lockout_after_five_wrong_attempts() -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
            "CODAF_WEBAUTHN_SETUP_CODE": "secret-setup-99",
        }
    )
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    hdrs = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}
    priv = ec.generate_private_key(ec.SECP256R1())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        for i in range(5):
            ch = (await client.post("/api/auth/webauthn/register/options", headers=hdrs)).json()[
                "challenge"
            ]
            cdj, att = _make_attestation_ceremony(
                priv, cred_id_bytes=f"c-{i}".encode(), challenge=ch
            )
            r = await client.post(
                "/api/auth/webauthn/register",
                json={"client_data_json": cdj, "attestation_object": att, "setup_code": "wrong"},
                headers=hdrs,
            )
            assert r.status_code == 403

        # 6th attempt even with CORRECT setup code is locked out!
        ch6 = (await client.post("/api/auth/webauthn/register/options", headers=hdrs)).json()[
            "challenge"
        ]
        cdj6, att6 = _make_attestation_ceremony(priv, cred_id_bytes=b"c-6", challenge=ch6)
        r_locked = await client.post(
            "/api/auth/webauthn/register",
            json={
                "client_data_json": cdj6,
                "attestation_object": att6,
                "setup_code": "secret-setup-99",
            },
            headers=hdrs,
        )
        assert r_locked.status_code == 403
        assert "locked" in r_locked.json()["detail"].lower()


async def test_github_vault_keeps_device_code_server_side_and_refuses_session_swap() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u.endswith("/login/device/code"):
            return httpx.Response(
                200,
                json={
                    "device_code": "secret-server-device-code",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 600,
                },
            )
        if u.endswith("/login/oauth/access_token"):
            assert "secret-server-device-code" in request.content.decode("utf-8")
            return httpx.Response(
                200, json={"access_token": "gho_owner_tok", "scope": "repo,read:org"}
            )
        if u.endswith("/user"):
            return httpx.Response(
                200, json={"login": "owner-gh", "name": "Owner", "email": "owner@example.com"}
            )
        return httpx.Response(404)

    vault = GitHubTokenVault(client_id="Iv1.test", transport=httpx.MockTransport(handler))
    started = await vault.start_device_flow()
    assert "flow_id" in started
    assert "device_code" not in started

    # Client-supplied arbitrary device_code / unknown flow_id rejected
    with pytest.raises(GitHubAuthError, match="flow"):
        await vault.poll_device_flow("secret-server-device-code")

    done = await vault.poll_device_flow(started["flow_id"])
    assert done["status"] == "authenticated"

    # Attempting to poll another flow while already authenticated MUST fail (no session swap!)
    started2 = await vault.start_device_flow()
    with pytest.raises(GitHubAuthError, match="already authenticated"):
        await vault.poll_device_flow(started2["flow_id"])
