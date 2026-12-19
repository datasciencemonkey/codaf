"""TDD (#138): "Sign in with secure code" (PartyFact spec §6.2) against a mock two-code IdP.

No live Databricks calls: every request goes to ``SecureCodeIdP`` through ``httpx.MockTransport``.
"""

from __future__ import annotations

import logging

import httpx
import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from codaf.auth.broker import CREDENTIAL_ROW_KEY, DatabricksCredentialBroker, OAuthTokenBundle
from codaf.auth.cred_store import EncryptedCredentialStore
from codaf.auth.secure_code import (
    MAX_CONFIRM_TRIES,
    NOT_ENABLED_MESSAGE,
    SECURE_CODE_CLIENT_ID,
    SECURE_CODE_ROW_KEY,
    SECURE_CODE_SCOPES,
    SESSION_SECONDS,
    SecureCodeError,
    SecureCodeSignIn,
    sign_in_for,
)
from secure_code_idp import SecureCodeIdP

HOST = "https://ws-138.cloud.databricks.com"


class _Clock:
    def __init__(self, t: float = 3_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _make(conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock):  # type: ignore[no-untyped-def]
    key = AESGCM.generate_key(bit_length=256)
    store = EncryptedCredentialStore(conn, active_key_id="k1", keys={"k1": key})
    transport = httpx.MockTransport(idp)
    broker = DatabricksCredentialBroker(
        conn=conn,
        cred_store=store,
        token_endpoint=f"{HOST}/oidc/v1/token",
        client_id=SECURE_CODE_CLIENT_ID,
        enable_offline_oauth=True,
        credential_key=SECURE_CODE_ROW_KEY,
        transport=transport,
        clock=clock,
        invalid_grant_backoff_seconds=0.0,
    )
    sign_in = SecureCodeSignIn(
        workspace_host=HOST, broker=broker, transport=transport, clock=clock
    )
    return store, broker, sign_in


def _walk_strings(obj: object) -> list[str]:
    if isinstance(obj, dict):
        return [s for k, v in obj.items() for s in (str(k), *_walk_strings(v))]
    if isinstance(obj, (list, tuple)):
        return [s for v in obj for s in _walk_strings(v)]
    return [str(obj)]


def _assert_no_secrets(obj: object, idp: SecureCodeIdP) -> None:
    text = " ".join(_walk_strings(obj))
    for secret in [*idp.issued, *idp.devices.keys(), "SERVER-ONLY"]:
        assert secret not in text


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def idp(clock: _Clock) -> SecureCodeIdP:
    return SecureCodeIdP(HOST, clock=clock)


async def test_start_uses_the_discovered_endpoint_and_never_the_guessed_one(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    _, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()

    assert idp.device_starts == [
        {"client_id": "databricks-cli", "scope": "all-apis offline_access"}
    ]
    assert SECURE_CODE_SCOPES == "all-apis offline_access"
    assert idp.wrong_path_hits == 0
    assert started["state"] == "code_shown"
    assert started["user_code"] == "WXYZ-1001"
    assert started["verification_uri"] == f"{HOST}/device/verification"
    assert started["tries_left"] == MAX_CONFIRM_TRIES == 3
    assert started["expires_in"] == 600
    assert started["flow_id"]
    _assert_no_secrets(started, idp)


async def test_missing_device_endpoint_is_the_not_enabled_state(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    idp.advertise_device_code = False  # the device grant is still listed: do not guess a path
    _, _, sign_in = _make(db_conn, idp, clock)
    with pytest.raises(SecureCodeError) as info:
        await sign_in.start()
    assert info.value.code == "not_enabled"
    assert info.value.message == NOT_ENABLED_MESSAGE
    assert "Workspace settings → Previews → Device code authorization" in NOT_ENABLED_MESSAGE
    assert idp.wrong_path_hits == 0
    assert idp.device_starts == []


async def test_endpoints_on_another_origin_are_refused(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    idp.device_endpoint_override = "https://attacker.example/oidc/v1/device/auth"
    _, _, sign_in = _make(db_conn, idp, clock)
    with pytest.raises(SecureCodeError) as info:
        await sign_in.start()
    assert info.value.code == "idp_error"
    assert idp.device_starts == []


async def test_confirm_sends_one_token_request_and_stores_its_own_encrypted_row(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    store, broker, sign_in = _make(db_conn, idp, clock)
    # An unrelated credential row (the old worker row) must not be touched.
    other = OAuthTokenBundle("other-at", "other-rt", clock.t + 3600, clock.t + 3600)
    await store.save(CREDENTIAL_ROW_KEY, other.to_dict())

    started = await sign_in.start()
    code = idp.confirmation_code_for(started["user_code"])
    result = await sign_in.confirm(started["flow_id"], f"  {code} ")

    assert len(idp.device_token_requests) == 1
    req = idp.device_token_requests[0]
    assert req["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code"
    assert req["client_id"] == "databricks-cli"
    assert req["confirmation_code"] == code
    assert req["device_code"].startswith("dc-")
    assert result["state"] == "signed_in"
    assert result["renews_until"] == clock.t + SESSION_SECONDS
    _assert_no_secrets(result, idp)

    raw, _ = await store.load(SECURE_CODE_ROW_KEY)
    assert raw is not None and raw["refresh_token"] in idp.valid_refresh
    async with db_conn.cursor() as cur:
        await cur.execute(
            "SELECT ciphertext FROM codaf.credentials WHERE key = %s", (SECURE_CODE_ROW_KEY,)
        )
        row = await cur.fetchone()
    assert row is not None and raw["refresh_token"].encode() not in bytes(row[0])
    assert (await store.load(CREDENTIAL_ROW_KEY))[0] == other.to_dict()
    assert await broker.get_access_token() == raw["access_token"]


async def test_three_wrong_confirmation_codes_end_the_flow(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    store, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    seen = []
    for _ in range(3):
        with pytest.raises(SecureCodeError) as info:
            await sign_in.confirm(started["flow_id"], "WRONG1")
        seen.append((info.value.code, info.value.tries_left, info.value.restart))
    assert seen == [
        ("invalid_confirmation_code", 2, False),
        ("invalid_confirmation_code", 1, False),
        ("too_many_tries", 0, True),
    ]
    assert len(idp.device_token_requests) == 3
    # The flow is gone: even the right code cannot finish it now.
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(
            started["flow_id"], idp.confirmation_code_for(started["user_code"])
        )
    assert info.value.code == "unknown_flow" and info.value.restart
    assert len(idp.device_token_requests) == 3
    assert (await store.load(SECURE_CODE_ROW_KEY))[0] is None


async def test_a_wrong_code_then_the_right_one_signs_in(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    _, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    with pytest.raises(SecureCodeError):
        await sign_in.confirm(started["flow_id"], "WRONG1")
    code = idp.confirmation_code_for(started["user_code"])
    assert (await sign_in.confirm(started["flow_id"], code))["state"] == "signed_in"


async def test_invalid_device_code_means_start_over(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    _, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    idp.devices.clear()  # the IdP forgot the device code (expired or already used)
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(started["flow_id"], "CONF0001")
    assert info.value.code == "invalid_device_code"
    assert info.value.restart is True
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(started["flow_id"], "CONF0001")
    assert info.value.code == "unknown_flow"


async def test_not_yet_approved_does_not_use_a_try(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    idp.auto_approve = False
    _, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(started["flow_id"], "CONF0001")
    assert info.value.code == "not_approved"
    assert info.value.tries_left == 3 and not info.value.restart
    code = idp.approve(started["user_code"])
    assert (await sign_in.confirm(started["flow_id"], code))["state"] == "signed_in"


async def test_an_expired_flow_must_start_over(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    _, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    clock.t += 601
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(started["flow_id"], "CONF0001")
    assert info.value.code == "flow_expired" and info.value.restart
    assert idp.device_token_requests == []


async def test_a_new_start_replaces_the_pending_flow(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    _, _, sign_in = _make(db_conn, idp, clock)
    first = await sign_in.start()
    second = await sign_in.start()
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(first["flow_id"], "CONF0001")
    assert info.value.code == "unknown_flow"
    code = idp.confirmation_code_for(second["user_code"])
    assert (await sign_in.confirm(second["flow_id"], code))["state"] == "signed_in"


async def test_a_token_reply_without_a_refresh_token_is_refused(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    idp.omit_refresh_token = True
    store, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(started["flow_id"], idp.confirmation_code_for(started["user_code"]))
    assert info.value.code == "idp_error" and info.value.restart
    assert (await store.load(SECURE_CODE_ROW_KEY))[0] is None


async def test_status_lifecycle_signed_out_signed_in_sign_in_again_and_sign_out(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    store, _, sign_in = _make(db_conn, idp, clock)
    other = OAuthTokenBundle("other-at", "other-rt", clock.t + 3600, clock.t + 99_999)
    await store.save(CREDENTIAL_ROW_KEY, other.to_dict())

    assert (await sign_in.status())["state"] == "signed_out"
    assert (await sign_in.status())["renews_until"] is None

    started = await sign_in.start()
    assert (await sign_in.status())["state"] == "signed_out"  # starting is not signing in
    signed_at = clock.t
    await sign_in.confirm(started["flow_id"], idp.confirmation_code_for(started["user_code"]))
    status = await sign_in.status()
    assert status["state"] == "signed_in"
    assert status["renews_until"] == signed_at + SESSION_SECONDS

    clock.t = signed_at + SESSION_SECONDS + 1
    status = await sign_in.status()
    assert status["state"] == "sign_in_again"
    assert status["renews_until"] is None

    out = await sign_in.sign_out()
    assert out["state"] == "signed_out"
    assert (await store.load(SECURE_CODE_ROW_KEY))[0] is None
    assert (await store.load(CREDENTIAL_ROW_KEY))[0] == other.to_dict()


async def test_signing_in_again_after_expiry_restores_the_session(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    _, broker, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    await sign_in.confirm(started["flow_id"], idp.confirmation_code_for(started["user_code"]))
    clock.t += SESSION_SECONDS + 1
    with pytest.raises(RuntimeError):
        await broker.get_access_token()
    assert (await sign_in.status())["state"] == "sign_in_again"

    again = await sign_in.start()
    await sign_in.confirm(again["flow_id"], idp.confirmation_code_for(again["user_code"]))
    assert (await sign_in.status())["state"] == "signed_in"


async def test_single_use_refresh_tokens_rotate_save_before_use(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    store, broker, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    await sign_in.confirm(started["flow_id"], idp.confirmation_code_for(started["user_code"]))
    first, _ = await store.load(SECURE_CODE_ROW_KEY)
    assert first is not None

    clock.t += 3600  # access token expired
    token = await broker.get_access_token()
    second, _ = await store.load(SECURE_CODE_ROW_KEY)
    assert second is not None
    assert token == second["access_token"] != first["access_token"]
    assert second["refresh_token"] != first["refresh_token"]
    assert first["refresh_token"] not in idp.valid_refresh  # single-use: consumed
    assert idp.refreshes == 1
    assert idp.token_requests[-1]["client_id"] == "databricks-cli"


async def test_nothing_secret_is_logged(
    db_conn: psycopg.AsyncConnection,
    idp: SecureCodeIdP,
    clock: _Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, broker, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    device_codes = list(idp.devices)
    with pytest.raises(SecureCodeError):
        await sign_in.confirm(started["flow_id"], "WRONG1")
    await sign_in.confirm(started["flow_id"], idp.confirmation_code_for(started["user_code"]))
    clock.t += 3600
    await broker.get_access_token()
    await sign_in.sign_out()
    for secret in [*idp.issued, *device_codes]:
        assert secret not in caplog.text


async def test_sign_in_for_finds_the_service_of_a_broker(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    _, broker, sign_in = _make(db_conn, idp, clock)
    assert sign_in_for(broker) is sign_in
    assert sign_in_for(object()) is None


async def test_an_off_origin_verification_uri_falls_back_to_the_workspace_page(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    idp.verification_uri_override = "https://phish.example/device"
    _, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    assert started["verification_uri"] == f"{HOST}/device/verification"


@pytest.mark.parametrize("expires_in", ["soon", -5, 10**9])
async def test_a_bad_expires_in_is_clamped_or_refused(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock, expires_in: object
) -> None:
    idp.expires_in_override = expires_in
    _, _, sign_in = _make(db_conn, idp, clock)
    if isinstance(expires_in, str):
        with pytest.raises(SecureCodeError) as info:
            await sign_in.start()
        assert info.value.code == "idp_error"
        return
    started = await sign_in.start()
    assert 60 <= started["expires_in"] <= 1800


@pytest.mark.parametrize(
    ("reply", "code", "restart", "tries"),
    [
        ((400, {"error": "access_denied"}), "access_denied", True, None),
        ((400, {"error": "expired_token"}), "flow_expired", True, None),
        ((503, {"error": "temporarily_unavailable"}), "idp_error", False, 3),
    ],
)
async def test_other_token_errors_map_to_restart_or_retry(
    db_conn: psycopg.AsyncConnection,
    idp: SecureCodeIdP,
    clock: _Clock,
    reply: tuple[int, dict],
    code: str,
    restart: bool,
    tries: int | None,
) -> None:
    _, _, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()
    idp.token_error = reply
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(started["flow_id"], "CONF0001")
    assert (info.value.code, info.value.restart) == (code, restart)
    if tries is not None:
        assert info.value.tries_left == tries


async def test_a_non_ascii_flow_id_is_an_unknown_flow_not_a_crash(
    db_conn: psycopg.AsyncConnection, idp: SecureCodeIdP, clock: _Clock
) -> None:
    _, _, sign_in = _make(db_conn, idp, clock)
    await sign_in.start()
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm("flöw-ïd-ünicode", "CONF0001")
    assert info.value.code == "unknown_flow"


async def test_a_store_failure_after_the_token_reply_is_a_restart_error(
    db_conn: psycopg.AsyncConnection,
    idp: SecureCodeIdP,
    clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, broker, sign_in = _make(db_conn, idp, clock)
    started = await sign_in.start()

    async def broken(bundle: OAuthTokenBundle) -> int:
        raise psycopg.OperationalError(f"db down while saving {bundle.refresh_token}")

    monkeypatch.setattr(broker, "adopt_session", broken)
    with pytest.raises(SecureCodeError) as info:
        await sign_in.confirm(started["flow_id"], idp.confirmation_code_for(started["user_code"]))
    assert info.value.code == "store_error" and info.value.restart
    assert info.value.http_status == 503
    for secret in idp.issued:
        assert secret not in caplog.text and secret not in str(info.value)


async def test_logged_idp_error_codes_are_sanitized(
    db_conn: psycopg.AsyncConnection,
    idp: SecureCodeIdP,
    clock: _Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    idp.start_error = (400, {"error": "bad\nFORGED log line " + "x" * 200})
    _, _, sign_in = _make(db_conn, idp, clock)
    with pytest.raises(SecureCodeError):
        await sign_in.start()
    assert "FORGED" not in caplog.text
    assert "other" in caplog.text
