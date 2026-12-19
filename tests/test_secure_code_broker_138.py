"""TDD (#138): the broker seams secure-code sign-in reuses.

`DatabricksCredentialBroker(credential_key=...)` keeps a session in its own `codaf.credentials`
row, so the secure-code login never shares a row with the old worker credential.
`adopt_session(bundle)` stores a fresh sign-in (save before the broker hands the token out) and
clears an earlier PAUSED_AUTH, so "Sign in again" works without a restart.
"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from codaf.auth.broker import CREDENTIAL_ROW_KEY, DatabricksCredentialBroker, OAuthTokenBundle
from codaf.auth.cred_store import EncryptedCredentialStore

TOKEN_EP = "https://ws-138.cloud.databricks.com/oidc/v1/token"
ROW = "secure_code_user"


def _store(conn: psycopg.AsyncConnection) -> EncryptedCredentialStore:
    key = AESGCM.generate_key(bit_length=256)
    return EncryptedCredentialStore(conn, active_key_id="k1", keys={"k1": key})


def _rotating_idp(seen: list[str]):  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        seen.append(form["refresh_token"])
        n = len(seen)
        return httpx.Response(
            200, json={"access_token": f"at-{n}", "refresh_token": f"rt-{n}", "expires_in": 3600}
        )

    return handler


def _bundle(
    now: float, *, access_left: float = 3600, session_left: float = 86_400
) -> OAuthTokenBundle:
    return OAuthTokenBundle(
        access_token="at-0",
        refresh_token="rt-0",
        access_expires_at=now + access_left,
        session_expires_at=now + session_left,
    )


async def test_credential_key_keeps_the_session_in_its_own_row(
    db_conn: psycopg.AsyncConnection,
) -> None:
    now = 1_000_000.0
    store = _store(db_conn)
    seen: list[str] = []
    broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store,
        token_endpoint=TOKEN_EP,
        credential_key=ROW,
        transport=httpx.MockTransport(_rotating_idp(seen)),
        clock=lambda: now,
    )
    await store.save(ROW, _bundle(now, access_left=10).to_dict())

    assert await broker.get_access_token() == "at-1"
    assert seen == ["rt-0"]
    raw, _ = await store.load(ROW)
    assert raw is not None and raw["refresh_token"] == "rt-1"
    assert (await store.load(CREDENTIAL_ROW_KEY))[0] is None

    assert await broker.forget_session() is True
    assert (await store.load(ROW))[0] is None


async def test_default_credential_key_is_unchanged(db_conn: psycopg.AsyncConnection) -> None:
    now = 1_000_000.0
    store = _store(db_conn)
    broker = DatabricksCredentialBroker(
        conn=db_conn, cred_store=store, token_endpoint=TOKEN_EP, clock=lambda: now
    )
    await store.save(CREDENTIAL_ROW_KEY, _bundle(now).to_dict())
    assert await broker.get_access_token() == "at-0"


async def test_adopt_session_persists_before_use_and_clears_paused_auth(
    db_conn: psycopg.AsyncConnection,
) -> None:
    clock = {"t": 2_000_000.0}
    store = _store(db_conn)
    broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store,
        token_endpoint=TOKEN_EP,
        credential_key=ROW,
        clock=lambda: clock["t"],
    )
    # An old session that ran past its 24 h cap pauses the broker.
    await store.save(ROW, _bundle(clock["t"], session_left=10).to_dict())
    clock["t"] += 60
    try:
        await broker.get_access_token()
    except RuntimeError:
        pass
    assert await broker.auth_state() == "PAUSED_AUTH"

    fresh = OAuthTokenBundle(
        access_token="at-new",
        refresh_token="rt-new",
        access_expires_at=clock["t"] + 3600,
        session_expires_at=clock["t"] + 86_400,
    )
    version = await broker.adopt_session(fresh)
    assert version >= 1
    raw, _ = await store.load(ROW)
    assert raw is not None and raw["refresh_token"] == "rt-new"
    assert await broker.auth_state() == "RUNNING"
    assert await broker.get_access_token() == "at-new"


async def test_refresh_failure_never_echoes_the_idp_body(db_conn: psycopg.AsyncConnection) -> None:
    now = 1_000_000.0
    store = _store(db_conn)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server_error", "detail": "IDP-SECRET-BODY"})

    broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store,
        token_endpoint=TOKEN_EP,
        credential_key=ROW,
        transport=httpx.MockTransport(handler),
        clock=lambda: now,
    )
    await store.save(ROW, _bundle(now, access_left=10).to_dict())
    try:
        await broker.get_access_token()
    except RuntimeError as exc:
        assert "IDP-SECRET-BODY" not in str(exc)
        assert "500" in str(exc) and "server_error" in str(exc)
    else:
        raise AssertionError("refresh failure must raise")
