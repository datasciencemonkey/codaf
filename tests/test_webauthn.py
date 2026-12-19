"""TDD tests for default-deny WebAuthn step-up backend, TOFU, and WS tickets."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import time

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from codaf.auth.webauthn import (
    WEBAUTHN_EXEMPT_ROUTES,
    WebAuthnError,
    WebAuthnService,
)
from codaf.config import load_settings
from codaf.protocols import InMemoryWebAuthnStore


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _gen_es256_keypair() -> tuple[ec.EllipticCurvePrivateKey, bytes]:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv, pub_pem


def _sign_assertion(
    priv: ec.EllipticCurvePrivateKey,
    *,
    cred_id: str,
    challenge: str,
    rp_id: str,
    origin: str,
    sign_count: int = 0,
    flags: int = 0x05,  # UP (0x01) | UV (0x04)
) -> dict[str, str]:
    client_data = json.dumps(
        {"type": "webauthn.get", "challenge": challenge, "origin": origin}
    ).encode("utf-8")
    rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    auth_data = rp_hash + bytes([flags]) + struct.pack(">I", sign_count)
    signed = auth_data + hashlib.sha256(client_data).digest()
    sig = priv.sign(signed, ec.ECDSA(hashes.SHA256()))
    return {
        "credential_id": cred_id,
        "client_data_json": _b64u(client_data),
        "authenticator_data": _b64u(auth_data),
        "signature": _b64u(sig),
    }


def _prod_settings(**overrides: str):
    env = {
        "CODAF_DEV_MODE": "false",
        "CODAF_OWNER_USER": "owner-1",
        "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
        "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
        "CODAF_WEBAUTHN_SETUP_CODE": "test-setup-code",
    }
    env.update(overrides)
    return load_settings(env)


async def test_tofu_registration_and_second_key_requires_step_up() -> None:
    settings = _prod_settings(CODAF_WEBAUTHN_SETUP_CODE="boot-code-99")
    svc = WebAuthnService(settings=settings, store=InMemoryWebAuthnStore())
    _, pem1 = _gen_es256_keypair()
    _, pem2 = _gen_es256_keypair()

    # Wrong setup code rejected on TOFU
    with pytest.raises(WebAuthnError, match="setup code"):
        await svc.register_credential(
            owner_user="owner-1",
            cred_id="k1",
            public_key_pem=pem1,
            setup_code="wrong",
        )

    # First registration with valid setup code succeeds
    await svc.register_credential(
        owner_user="owner-1",
        cred_id="k1",
        public_key_pem=pem1,
        setup_code="boot-code-99",
    )

    # Second registration without existing-key step-up is rejected
    with pytest.raises(WebAuthnError, match="existing credential"):
        await svc.register_credential(
            owner_user="owner-1",
            cred_id="k2",
            public_key_pem=pem2,
            setup_code="boot-code-99",
            step_up_verified=False,
        )

    # Second registration WITH step-up succeeds
    await svc.register_credential(
        owner_user="owner-1",
        cred_id="k2",
        public_key_pem=pem2,
        step_up_verified=True,
    )
    assert len(await svc.store.list_credentials("owner-1")) == 2


async def test_assertion_verifies_uv_rpid_body_hash_replay_and_sign_count() -> None:
    settings = _prod_settings()
    svc = WebAuthnService(settings=settings, store=InMemoryWebAuthnStore())
    priv, pub_pem = _gen_es256_keypair()
    await svc.register_credential(
        owner_user="owner-1", cred_id="k1", public_key_pem=pub_pem, setup_code="test-setup-code"
    )

    body = b'{"approved":true}'
    body_hash = hashlib.sha256(body).hexdigest()
    path_q = "/api/tickets/f1/1/approve?force=0"

    # Challenge TTL > 120s rejected
    with pytest.raises(ValueError, match="120"):
        svc.issue_challenge("owner-1", "POST", path_q, body_hash, ttl_seconds=121)

    # 1. Valid synced-passkey assertion (0 -> 0 sign_count allowed)
    ch = svc.issue_challenge("owner-1", "POST", path_q, body_hash)
    assertion = _sign_assertion(
        priv,
        cred_id="k1",
        challenge=ch.challenge,
        rp_id="codaf.cloud.databricksapps.com",
        origin="https://codaf.cloud.databricksapps.com",
        sign_count=0,
    )
    await svc.verify_assertion("owner-1", "POST", path_q, body_hash, assertion)

    # 2. Replay of consumed challenge rejected
    with pytest.raises(WebAuthnError, match="challenge"):
        await svc.verify_assertion("owner-1", "POST", path_q, body_hash, assertion)

    # 3. Body tampering rejected
    ch2 = svc.issue_challenge("owner-1", "POST", path_q, body_hash)
    a2 = _sign_assertion(
        priv,
        cred_id="k1",
        challenge=ch2.challenge,
        rp_id="codaf.cloud.databricksapps.com",
        origin="https://codaf.cloud.databricksapps.com",
        sign_count=5,
    )
    tampered_hash = hashlib.sha256(b'{"approved":false}').hexdigest()
    with pytest.raises(WebAuthnError, match="binding"):
        await svc.verify_assertion("owner-1", "POST", path_q, tampered_hash, a2)

    # 4. UV bit missing rejected
    ch3 = svc.issue_challenge("owner-1", "POST", path_q, body_hash)
    a3 = _sign_assertion(
        priv,
        cred_id="k1",
        challenge=ch3.challenge,
        rp_id="codaf.cloud.databricksapps.com",
        origin="https://codaf.cloud.databricksapps.com",
        flags=0x01,  # UP only, NO UV
    )
    with pytest.raises(WebAuthnError, match="UV"):
        await svc.verify_assertion("owner-1", "POST", path_q, body_hash, a3)

    # 5. Sign-count progression 0 -> 5 succeeds, then 5 -> 5 rejected
    ch4 = svc.issue_challenge("owner-1", "POST", path_q, body_hash)
    a4 = _sign_assertion(
        priv,
        cred_id="k1",
        challenge=ch4.challenge,
        rp_id="codaf.cloud.databricksapps.com",
        origin="https://codaf.cloud.databricksapps.com",
        sign_count=5,
    )
    await svc.verify_assertion("owner-1", "POST", path_q, body_hash, a4)

    ch5 = svc.issue_challenge("owner-1", "POST", path_q, body_hash)
    a5 = _sign_assertion(
        priv,
        cred_id="k1",
        challenge=ch5.challenge,
        rp_id="codaf.cloud.databricksapps.com",
        origin="https://codaf.cloud.databricksapps.com",
        sign_count=5,
    )
    with pytest.raises(WebAuthnError, match="sign_count"):
        await svc.verify_assertion("owner-1", "POST", path_q, body_hash, a5)


async def test_expired_challenge_and_single_use_ws_ticket() -> None:
    now = 1_000_000.0
    settings = _prod_settings()
    svc = WebAuthnService(
        settings=settings,
        store=InMemoryWebAuthnStore(),
        clock=lambda: now,
    )
    priv, pub_pem = _gen_es256_keypair()
    await svc.register_credential(
        owner_user="owner-1", cred_id="k1", public_key_pem=pub_pem, setup_code="test-setup-code"
    )

    ch = svc.issue_challenge("owner-1", "POST", "/api/x", "abc", ttl_seconds=60)
    now += 61.0
    assertion = _sign_assertion(
        priv,
        cred_id="k1",
        challenge=ch.challenge,
        rp_id="codaf.cloud.databricksapps.com",
        origin="https://codaf.cloud.databricksapps.com",
    )
    with pytest.raises(WebAuthnError, match="expired"):
        await svc.verify_assertion("owner-1", "POST", "/api/x", "abc", assertion)

    # Single-use WS ticket bound to session_id
    ticket = svc.mint_ws_ticket("owner-1", session_id="term-7", ttl_seconds=60)
    assert svc.consume_ws_ticket("owner-1", ticket, session_id="term-wrong") is False
    assert svc.consume_ws_ticket("owner-1", ticket, session_id="term-7") is True
    # Consumed once -> replay fails
    assert svc.consume_ws_ticket("owner-1", ticket, session_id="term-7") is False
    assert time.time() > 0


def test_webauthn_exempt_routes_snapshot_contains_no_privileged_endpoints() -> None:
    expected = frozenset(
        {
            ("POST", "/api/auth/webauthn/challenge"),
            ("POST", "/api/auth/webauthn/register/options"),
            ("POST", "/api/auth/webauthn/register"),
            ("POST", "/api/tickets/draft"),
            ("POST", "/api/preferences/suggest"),
            ("POST", "/api/a2ui/turn"),
            ("POST", "/api/a2ui/event"),
            ("POST", "/api/github/auth/poll"),
            ("POST", "/api/install/claim"),  # #189: before any owner exists
        }
    )
    assert WEBAUTHN_EXEMPT_ROUTES == expected
