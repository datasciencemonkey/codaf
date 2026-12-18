"""TDD: the Night Owl mode end to end against a mocked IdP and real Postgres (#122).

Real `DatabricksCredentialBroker`, real `DatabricksDeviceCodeClient`, real `codaf.credentials` and
`codaf.terminal_auth_mode` rows; only the IdP (an `httpx.MockTransport`) and time are fake. No
network, no real tokens.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

EXTRAS_SRC = Path(__file__).resolve().parent.parent / "extras" / "codaf_night_owl"
if str(EXTRAS_SRC) not in sys.path:
    sys.path.insert(0, str(EXTRAS_SRC))

from codaf_night_owl.mode import (  # noqa: E402
    MAX_LEASE_SECONDS,
    MODE_ID,
    NightOwlMode,
    NightOwlState,
)
from codaf_night_owl.plugin import NightOwlAuthPlugin  # noqa: E402
from codaf_night_owl.prerequisites import unavailable_hint  # noqa: E402

from codaf.auth.broker import CREDENTIAL_ROW_KEY, DatabricksCredentialBroker  # noqa: E402
from codaf.auth.cred_store import EncryptedCredentialStore, derive_keyring  # noqa: E402
from codaf.auth.databricks_oidc import DatabricksDeviceCodeClient  # noqa: E402
from codaf.terminal.auth_modes import (  # noqa: E402
    OBO_MODE_ID,
    PostgresTerminalAuthModeStore,
    TerminalAuthModeError,
    TerminalAuthModes,
)
from codaf.terminal.bearer_source import OBO_MODE, Bearer, TerminalBearerSource  # noqa: E402
from night_owl_idp import MockIdP  # noqa: E402

WS = "https://ws-122.cloud.databricks.com"
KEY = "v1:night-owl-test-key"
OWNER = "owner-122"


class ManualTime:
    """Fake wall clock; `sleep` parks until the test advances time past the deadline."""

    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []

    def clock(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append((self.t + seconds, fut))
        await fut

    @property
    def parked(self) -> int:
        return sum(1 for _, f in self._waiters if not f.done())

    async def advance(self, seconds: float) -> None:
        self.t += seconds
        for deadline, fut in list(self._waiters):
            if deadline <= self.t and not fut.done():
                fut.set_result(None)
        self._waiters = [(d, f) for d, f in self._waiters if not f.done()]
        await asyncio.sleep(0.05)


async def until(cond: Callable[[], bool], timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not cond():
        if loop.time() > deadline:
            raise AssertionError("condition never became true")
        await asyncio.sleep(0.01)


_RIGS: list[Any] = []


@pytest.fixture(autouse=True)
async def _close_rigs() -> Any:
    yield
    while _RIGS:
        await _RIGS.pop().mode.aclose()


async def _obo() -> Bearer:
    return Bearer(token="obo-tok", expires_on=2_000_000_000, origin="obo")


class Rig:
    """One app boot: seam + knob controller + broker + device client + Night Owl mode."""

    def __init__(self, conn: psycopg.AsyncConnection, idp: MockIdP, mt: ManualTime) -> None:
        active, aead, hmac_keys = derive_keyring(KEY)
        transport = httpx.MockTransport(idp)
        self.cred_store = EncryptedCredentialStore(conn, active_key_id=active, keys=aead)
        self.broker = DatabricksCredentialBroker(
            conn=conn,
            cred_store=self.cred_store,
            token_endpoint=f"{WS}/oidc/v1/token",
            client_id="codaf-custom-oauth-app",
            transport=transport,
            clock=mt.clock,
            invalid_grant_backoff_seconds=0.0,
        )
        self.device = DatabricksDeviceCodeClient(
            workspace_host=WS,
            cred_store=self.cred_store,
            client_id="codaf-custom-oauth-app",
            transport=transport,
            clock=mt.clock,
        )
        self.seam = TerminalBearerSource(_obo)
        self.swaps: list[str] = []
        self.seam.add_listener(lambda: self.swaps.append(self.seam.mode))
        self.modes = TerminalAuthModes(
            self.seam,
            obo_source=_obo,
            store=PostgresTerminalAuthModeStore(
                conn, hmac_keys=hmac_keys, active_hmac_key_id=active
            ),
            owner_user=OWNER,
        )
        self.mode = NightOwlMode(
            broker=self.broker,
            device_client=self.device,
            workspace_host=WS,
            clock=mt.clock,
            sleep=mt.sleep,
        )
        self.modes.register(self.mode)
        _RIGS.append(self)

    async def status(self) -> dict[str, Any]:
        knob = await self.modes.knob()
        assert knob is not None
        return next(o for o in knob["options"] if o["id"] == MODE_ID)


async def _approve_device_flow(rig: Rig, idp: MockIdP, mt: ManualTime) -> None:
    await rig.modes.select(MODE_ID)
    assert rig.mode.state is NightOwlState.ENABLING
    idp.approved = True
    await until(lambda: mt.parked > 0)
    await mt.advance(5)
    await rig.mode.wait_flow()
    assert rig.mode.state is NightOwlState.ACTIVE


async def test_device_code_flow_keeps_the_code_server_side_and_activates_on_approval(
    db_conn: psycopg.AsyncConnection,
) -> None:
    idp, mt = MockIdP(WS, pending_polls=10**6), ManualTime()
    rig = Rig(db_conn, idp, mt)

    await rig.modes.select(MODE_ID)
    st = await rig.status()
    assert st["state"] == "enabling"
    assert st["user_code"] == "OWL-0001" and st["verification_uri"] == f"{WS}/oidc/device"
    assert st["flow_id"] and len(st["flow_id"]) >= 12
    assert "SERVER-ONLY" not in json.dumps(await rig.modes.knob())  # device_code never leaks
    assert idp.device_scopes == [
        "model-serving ai-gateway unity-catalog genie files offline_access"
    ]
    assert rig.seam.mode == OBO_MODE and (await rig.seam()).token == "obo-tok"  # type: ignore[union-attr]

    # Pending polls change nothing; a slow_down backs the interval off by 5s.
    await until(lambda: mt.parked > 0)
    await mt.advance(1)
    await until(lambda: idp.device_polls == 1)
    idp.slow_down_once = True
    await until(lambda: mt.parked > 0)
    await mt.advance(1)
    await until(lambda: idp.device_polls == 2)
    await until(lambda: mt.parked > 0)
    await mt.advance(1)  # still inside the backed-off 6s interval: no poll
    assert idp.device_polls == 2

    idp.approved = True
    await mt.advance(6)
    await rig.mode.wait_flow()
    assert rig.mode.state is NightOwlState.ACTIVE
    assert rig.seam.mode == "Night Owl" and rig.swaps == ["Night Owl"]
    bearer = await rig.seam()
    assert bearer is not None and bearer.token == idp.issued_access[-1]
    assert bearer.origin == "broker"
    assert bearer.expires_on <= mt.t + MAX_LEASE_SECONDS
    st = await rig.status()
    assert st["state"] == "active" and st["user_code"] is None and st["can_forget"] is True
    assert st["token_expires_at"] == int(mt.t + 3600)
    assert st["next_refresh_at"] == int(mt.t + 3600 - 1200)
    assert st["session_expires_at"] == int(mt.t + 86_400)
    raw, _ = await rig.cred_store.load(CREDENTIAL_ROW_KEY)
    assert raw is not None and raw["refresh_token"] in idp.valid_refresh


async def test_declined_sign_in_stays_on_obo_with_a_calm_error(
    db_conn: psycopg.AsyncConnection,
) -> None:
    idp, mt = MockIdP(WS, pending_polls=10**6), ManualTime()
    rig = Rig(db_conn, idp, mt)
    await rig.modes.select(MODE_ID)
    idp.deny = True
    await until(lambda: mt.parked > 0)
    await mt.advance(5)
    await rig.mode.wait_flow()
    st = await rig.status()
    assert st["state"] == "off" and "declined" in (st["error"] or "")
    assert rig.seam.mode == OBO_MODE and rig.modes.selected == OBO_MODE_ID


async def test_rotates_unattended_ahead_of_expiry_persisting_each_single_use_token(
    db_conn: psycopg.AsyncConnection,
) -> None:
    idp, mt = MockIdP(WS, pending_polls=0), ManualTime()
    rig = Rig(db_conn, idp, mt)
    await _approve_device_flow(rig, idp, mt)
    first = (await rig.seam()).token  # type: ignore[union-attr]

    served: list[str] = []
    for _ in range(4):  # four rotations, nobody at the keyboard
        await until(lambda: mt.parked > 0)
        await mt.advance(2400)
        await until(lambda: idp.refreshes == len(served) + 1)
        await until(lambda: rig.mode.rotator.next_refresh_at is not None
                    and rig.mode.rotator.next_refresh_at > mt.t)
        bearer = await rig.seam()
        assert bearer is not None and bearer.expires_on > mt.t
        served.append(bearer.token)
        raw, _ = await rig.cred_store.load(CREDENTIAL_ROW_KEY)
        assert raw is not None and raw["refresh_token"] in idp.valid_refresh  # persisted
    assert len(set([first, *served])) == 5
    assert served[-1] == idp.issued_access[-1]


async def test_invalid_grant_pauses_serves_nothing_and_re_login_recovers(
    db_conn: psycopg.AsyncConnection,
) -> None:
    idp, mt = MockIdP(WS, pending_polls=0), ManualTime()
    rig = Rig(db_conn, idp, mt)
    await _approve_device_flow(rig, idp, mt)

    idp.revoke_all()
    await until(lambda: mt.parked > 0)
    await mt.advance(2400)
    await until(lambda: rig.mode.state is NightOwlState.PAUSED_AUTH)
    assert await rig.seam() is None  # never the stale token, never a silent OBO fallback
    assert rig.seam.mode == "Night Owl" and rig.modes.selected == MODE_ID
    st = await rig.status()
    assert st["state"] == "paused_auth" and "Sign in again" in (st["error"] or "")

    # A declined re-login keeps it PAUSED (still selected, still serving nothing) with the reason.
    idp.revoked = False
    idp.deny = True
    await rig.modes.select(MODE_ID)
    await until(lambda: mt.parked > 0)
    await mt.advance(5)
    await rig.mode.wait_flow()
    st = await rig.status()
    assert st["state"] == "paused_auth" and "declined" in (st["error"] or "")
    assert await rig.seam() is None and rig.modes.selected == MODE_ID

    idp.deny = False
    await _approve_device_flow(rig, idp, mt)  # the bar's re-login CTA is just "turn on" again
    assert (await rig.seam()).token == idp.issued_access[-1]  # type: ignore[union-attr]


async def test_mode_survives_a_restart_and_keeps_rotating(db_conn: psycopg.AsyncConnection) -> None:
    idp, mt = MockIdP(WS, pending_polls=0), ManualTime()
    rig = Rig(db_conn, idp, mt)
    await _approve_device_flow(rig, idp, mt)
    await rig.mode.aclose()  # shutdown: background stops, choice stays persisted

    reborn = Rig(db_conn, idp, mt)
    await reborn.modes.restore()
    assert reborn.mode.state is NightOwlState.ACTIVE and reborn.seam.mode == "Night Owl"
    assert (await reborn.seam()).token == idp.issued_access[-1]  # type: ignore[union-attr]
    before = idp.refreshes
    await until(lambda: mt.parked > 0)
    await mt.advance(2400)
    await until(lambda: idp.refreshes == before + 1)
    await reborn.mode.aclose()


async def test_off_reverts_immediately_and_forget_wipes_the_refresh_token_row(
    db_conn: psycopg.AsyncConnection,
) -> None:
    idp, mt = MockIdP(WS, pending_polls=0), ManualTime()
    rig = Rig(db_conn, idp, mt)
    await _approve_device_flow(rig, idp, mt)

    await rig.modes.select(OBO_MODE_ID)
    assert rig.seam.mode == OBO_MODE and (await rig.seam()).token == "obo-tok"  # type: ignore[union-attr]
    assert rig.mode.rotator.running is False
    st = await rig.status()
    assert st["state"] == "off" and st["can_forget"] is True

    # ON again with a stored credential: no new device-code flow is needed.
    flows = len(idp.device_scopes)
    await rig.modes.select(MODE_ID)
    assert rig.mode.state is NightOwlState.ACTIVE and len(idp.device_scopes) == flows

    await rig.modes.forget(MODE_ID)
    assert (await rig.cred_store.load(CREDENTIAL_ROW_KEY))[0] is None
    assert rig.seam.mode == OBO_MODE and (await rig.status())["can_forget"] is False
    reborn = Rig(db_conn, idp, mt)
    await reborn.modes.restore()
    assert reborn.seam.mode == OBO_MODE


async def test_never_serves_a_token_inside_the_last_minute(
    db_conn: psycopg.AsyncConnection,
) -> None:
    idp, mt = MockIdP(WS, pending_polls=0, access_ttl=3600), ManualTime()
    rig = Rig(db_conn, idp, mt)
    await _approve_device_flow(rig, idp, mt)
    await rig.mode.rotator.stop()  # simulate a stuck rotator
    idp.revoke_all()
    mt.t += 3600 - 30
    assert await rig.seam() is None
    assert rig.mode.state is NightOwlState.PAUSED_AUTH


async def test_plugin_registers_unavailable_without_offline_oauth() -> None:
    seam = TerminalBearerSource(_obo)

    class _Store:
        async def get(self, owner: str) -> str | None:
            return None

        async def set(self, owner: str, mode_id: str) -> None:
            pass

    modes = TerminalAuthModes(seam, obo_source=_obo, store=_Store(), owner_user=OWNER)

    class _Ctx:
        terminal_modes = modes
        broker = object()
        device_code_client = None

        class settings:  # noqa: N801
            enable_offline_oauth = False

    plugin = NightOwlAuthPlugin()
    await plugin.start(_Ctx())
    knob = await modes.knob()
    assert knob is not None
    owl = knob["options"][1]
    assert owl["label"] == "Night Owl" and owl["state"] == "unavailable"
    assert owl["detail"] == unavailable_hint(
        ["enable_offline_oauth=true", "oauth_client_id=CLIENT_ID"]
    )
    with pytest.raises(TerminalAuthModeError):
        await modes.select(MODE_ID)
    assert seam.mode == OBO_MODE


@pytest.mark.parametrize(
    ("uri", "ok"),
    [
        ("https://ws-122.cloud.databricks.com/oidc/device", True),
        ("https://accounts.cloud.databricks.com/oidc/device", True),
        ("https://adb-1.azuredatabricks.net/oidc/device", True),
        ("https://ws-122.cloud.databricks.com@evil.example/oidc/device", False),
        ("https://user:pw@ws-122.cloud.databricks.com/oidc/device", False),
        ("https://evil.example/oidc/device", False),
        ("https://databricks.com.evil.example/x", False),
        ("http://ws-122.cloud.databricks.com/oidc/device", False),
        ("http://127.0.0.1:4242/oidc/device", True),  # loopback mock IdP only
        ("javascript:alert(1)", False),
    ],
)
def test_verification_link_is_pinned_to_databricks_hosts(uri: str, ok: bool) -> None:
    """Review M2: never hand the owner a sign-in link to a lookalike or userinfo-trick host."""
    from codaf_night_owl.mode import _safe_verification_uri

    if ok:
        assert _safe_verification_uri(uri, workspace_host=WS) == uri
    else:
        with pytest.raises(TerminalAuthModeError):
            _safe_verification_uri(uri, workspace_host=WS)
