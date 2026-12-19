"""TDD: broker refresh and sign-out seams (#122; secure-code sign-out uses `forget_session`).

`get_access_bearer(min_valid_seconds=...)` lets a background refresher rotate the single-use refresh
token *before* consumers' caches could outlive the access token, and `forget_session()` wipes the
stored refresh-token row. Every refresh persists the rotated token before the new bearer is used.
"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from codaf.auth.broker import CREDENTIAL_ROW_KEY, DatabricksCredentialBroker, OAuthTokenBundle
from codaf.auth.cred_store import EncryptedCredentialStore

TOKEN_EP = "https://ws-122.cloud.databricks.com/oidc/v1/token"


class _SingleUseIdP:
    """Mock IdP: every refresh token works exactly once and rotates (device-code semantics)."""

    def __init__(self, first_refresh: str = "rt-0") -> None:
        self.valid = {first_refresh}
        self.n = 0
        self.seen: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        rt = form["refresh_token"]
        self.seen.append(rt)
        if rt not in self.valid:
            return httpx.Response(400, json={"error": "invalid_grant"})
        self.valid.discard(rt)
        self.n += 1
        self.valid.add(f"rt-{self.n}")
        return httpx.Response(
            200,
            json={
                "access_token": f"at-{self.n}",
                "refresh_token": f"rt-{self.n}",
                "expires_in": 3600,
            },
        )


class _RecordingStore(EncryptedCredentialStore):
    def __init__(self, *args, events: list[str], **kwargs):  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self.events = events

    async def save(self, key_name, payload, *, expected_version=None, conn=None):  # type: ignore[no-untyped-def]
        version = await super().save(
            key_name, payload, expected_version=expected_version, conn=conn
        )
        self.events.append(f"persisted:{payload['refresh_token']}")
        return version


def _store(
    conn: psycopg.AsyncConnection, events: list[str] | None = None
) -> EncryptedCredentialStore:
    key = AESGCM.generate_key(bit_length=256)
    if events is None:
        return EncryptedCredentialStore(conn, active_key_id="k1", keys={"k1": key})
    return _RecordingStore(conn, active_key_id="k1", keys={"k1": key}, events=events)


async def _seed(store: EncryptedCredentialStore, *, now: float, access_left: float) -> None:
    await store.save(
        CREDENTIAL_ROW_KEY,
        OAuthTokenBundle(
            access_token="at-0",
            refresh_token="rt-0",
            access_expires_at=now + access_left,
            session_expires_at=now + 80_000,
        ).to_dict(),
    )


def _broker(conn, store, idp, clock) -> DatabricksCredentialBroker:  # type: ignore[no-untyped-def]
    return DatabricksCredentialBroker(
        conn=conn,
        cred_store=store,
        token_endpoint=TOKEN_EP,
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(idp),
        clock=clock,
        invalid_grant_backoff_seconds=0.0,
    )


async def test_min_valid_seconds_forces_an_early_rotation_and_reports_expiry(
    db_conn: psycopg.AsyncConnection,
) -> None:
    now = 5_000_000.0
    store = _store(db_conn)
    await _seed(store, now=now, access_left=900)  # 15 min left: fine for the default skew
    idp = _SingleUseIdP()
    broker = _broker(db_conn, store, idp, lambda: now)

    tok, exp = await broker.get_access_bearer()
    assert (tok, exp) == ("at-0", now + 900)
    assert idp.n == 0

    # A refresher that needs >= 20 min of validity rotates now, not at T-60s.
    tok, exp = await broker.get_access_bearer(min_valid_seconds=1200)
    assert (tok, exp) == ("at-1", now + 3600)
    assert idp.seen == ["rt-0"]
    raw, _ = await store.load(CREDENTIAL_ROW_KEY)
    assert raw is not None and raw["refresh_token"] == "rt-1"


async def test_each_rotation_persists_the_new_single_use_token_before_it_is_used(
    db_conn: psycopg.AsyncConnection,
) -> None:
    now = 6_000_000.0
    events: list[str] = []
    store = _store(db_conn, events)
    await _seed(store, now=now, access_left=10)
    events.clear()
    idp = _SingleUseIdP()
    clock = {"t": now}
    broker = _broker(db_conn, store, idp, lambda: clock["t"])

    for _ in range(3):
        tok, _ = await broker.get_access_bearer(min_valid_seconds=1200)
        events.append(f"used:{tok}")
        clock["t"] += 3600
    # Persist-before-use on every rotation; and each refresh used the previously persisted token
    # (the IdP rejects reuse), so a restart between rotations can always continue.
    assert events == [
        "persisted:rt-1", "used:at-1", "persisted:rt-2", "used:at-2", "persisted:rt-3", "used:at-3"
    ]
    assert idp.seen == ["rt-0", "rt-1", "rt-2"]

    # A fresh broker (a restart) picks up the last persisted single-use token.
    clock["t"] += 3600
    reborn = _broker(db_conn, store, idp, lambda: clock["t"])
    tok, _ = await reborn.get_access_bearer(min_valid_seconds=1200)
    assert tok == "at-4" and idp.seen[-1] == "rt-3"


async def test_invalid_grant_pauses_and_never_returns_the_stale_access_token(
    db_conn: psycopg.AsyncConnection,
) -> None:
    now = 7_000_000.0
    store = _store(db_conn)
    await _seed(store, now=now, access_left=600)  # still valid for 10 min
    idp = _SingleUseIdP(first_refresh="someone-else")  # the IdP revoked our token
    broker = _broker(db_conn, store, idp, lambda: now)
    with pytest.raises(RuntimeError, match="PAUSED_AUTH"):
        await broker.get_access_bearer(min_valid_seconds=1200)
    assert await broker.auth_state() == "PAUSED_AUTH"


async def test_forget_session_wipes_the_row_and_memory(db_conn: psycopg.AsyncConnection) -> None:
    now = 8_000_000.0
    store = _store(db_conn)
    await _seed(store, now=now, access_left=3000)
    broker = _broker(db_conn, store, _SingleUseIdP(), lambda: now)
    assert (await broker.get_access_bearer())[0] == "at-0"

    assert await broker.forget_session() is True
    assert (await store.load(CREDENTIAL_ROW_KEY))[0] is None
    assert await broker.auth_state() in {"UNAUTHENTICATED", "INTERACTIVE_OBO_ONLY"}
    with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
        await broker.get_access_bearer()
    assert await broker.forget_session() is False  # idempotent


async def test_store_delete_is_scoped_to_one_key(db_conn: psycopg.AsyncConnection) -> None:
    store = _store(db_conn)
    await store.save("databricks_oauth", {"refresh_token": "x"})
    await store.save("other_row", {"v": 1})
    assert await store.delete("databricks_oauth") is True
    assert await store.delete("databricks_oauth") is False
    assert (await store.load("other_row"))[0] == {"v": 1}


async def test_a_rotated_token_that_failed_to_persist_is_persisted_before_any_reuse(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Review H3: a non-OSError write failure after IdP rotation must not strand the session."""
    now = 9_000_000.0

    class FailOnce(EncryptedCredentialStore):
        fail = 0

        async def save(self, key_name, payload, *, expected_version=None, conn=None):  # type: ignore[no-untyped-def]
            if self.fail:
                self.fail -= 1
                raise psycopg.OperationalError("server closed the connection unexpectedly")
            return await super().save(
                key_name, payload, expected_version=expected_version, conn=conn
            )

    key = AESGCM.generate_key(bit_length=256)
    store = FailOnce(db_conn, active_key_id="k1", keys={"k1": key})
    await _seed(store, now=now, access_left=10)
    idp = _SingleUseIdP()
    broker = _broker(db_conn, store, idp, lambda: now)

    store.fail = 3  # every in-transaction retry fails (e.g. the connection dropped)
    with pytest.raises(psycopg.OperationalError):
        await broker.get_access_bearer(min_valid_seconds=1200)
    assert idp.seen == ["rt-0"]  # rt-0 is now consumed at the IdP; rt-1 exists only in memory

    tok, _ = await broker.get_access_bearer(min_valid_seconds=1200)
    assert tok == "at-1" and idp.seen == ["rt-0"]  # no second refresh, no invalid_grant
    raw, _ = await store.load(CREDENTIAL_ROW_KEY)
    assert raw is not None and raw["refresh_token"] == "rt-1"
    assert await broker.auth_state() != "PAUSED_AUTH"
