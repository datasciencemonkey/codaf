"""TDD: the neutral terminal bearer-mode knob in core (#122).

Core only knows `obo` plus whatever a registered auth plugin supplies. With no plugin (the
Marketplace build) the knob is absent and OBO is the only mode. The selected mode is persisted in a
row-HMAC'd Lakebase row so unattended agents keep their mode across restarts and redeploys.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from codaf.auth.cred_store import derive_keyring
from codaf.terminal.auth_modes import (
    OBO_MODE_ID,
    InMemoryTerminalAuthModeStore,
    PostgresTerminalAuthModeStore,
    TerminalAuthModes,
)
from codaf.terminal.bearer_source import OBO_MODE, Bearer, TerminalBearerSource

OWNER = "owner-122"


async def _obo() -> Bearer:
    return Bearer(token="obo-tok", expires_on=2_000_000_000, origin="obo")


async def _alt() -> Bearer:
    return Bearer(token="alt-tok", expires_on=2_000_000_000, origin="broker")


class FakeMode:
    """A plugin-supplied mode as core sees it (no plugin names in core)."""

    mode_id = "unattended"
    label = "Unattended"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.controller: TerminalAuthModes | None = None

    def bind(self, controller: TerminalAuthModes) -> None:
        self.controller = controller

    async def knob_status(self) -> dict[str, Any]:
        return {"state": "off", "badge": "Unattended · off"}

    async def turn_on(self) -> None:
        self.calls.append("on")
        assert self.controller is not None
        await self.controller.activate(self.mode_id, _alt, scopes=("model-serving",))

    async def turn_off(self) -> None:
        self.calls.append("off")

    async def forget(self) -> None:
        self.calls.append("forget")

    async def resume(self) -> None:
        self.calls.append("resume")
        assert self.controller is not None
        await self.controller.activate(self.mode_id, _alt, scopes=("model-serving",))


def _modes(store: Any = None) -> tuple[TerminalAuthModes, TerminalBearerSource, list[str]]:
    seam = TerminalBearerSource(_obo)
    fired: list[str] = []
    seam.add_listener(lambda: fired.append(seam.mode))
    modes = TerminalAuthModes(
        seam, obo_source=_obo, store=store or InMemoryTerminalAuthModeStore(), owner_user=OWNER
    )
    return modes, seam, fired


async def test_no_plugin_means_no_knob_and_obo_only() -> None:
    modes, seam, _ = _modes()
    assert await modes.knob() is None
    assert modes.selected == OBO_MODE_ID
    with pytest.raises(LookupError):
        await modes.select("unattended")
    await modes.restore()  # nothing persisted, nothing registered: still OBO
    assert seam.mode == OBO_MODE


async def test_register_rejects_obo_duplicates_and_bad_ids() -> None:
    modes, _, _ = _modes()
    bad = FakeMode()
    bad.mode_id = "obo"
    with pytest.raises(ValueError):
        modes.register(bad)
    weird = FakeMode()
    weird.mode_id = "Has Spaces/../"
    with pytest.raises(ValueError):
        modes.register(weird)
    modes.register(FakeMode())
    with pytest.raises(ValueError):
        modes.register(FakeMode())


async def test_knob_lists_server_labels_and_plugin_status() -> None:
    modes, _, _ = _modes()
    modes.register(FakeMode())
    knob = await modes.knob()
    assert knob is not None
    assert knob["selected"] == "obo"
    assert [o["id"] for o in knob["options"]] == ["obo", "unattended"]
    assert knob["options"][0]["label"] == OBO_MODE
    alt = knob["options"][1]
    assert alt["label"] == "Unattended" and alt["badge"] == "Unattended · off"


async def test_selecting_swaps_the_seam_notifies_listeners_and_off_reverts_immediately() -> None:
    modes, seam, fired = _modes()
    mode = FakeMode()
    modes.register(mode)

    await modes.select("unattended")
    assert seam.mode == "Unattended" and seam.scopes == ("model-serving",)
    assert (await seam()).token == "alt-tok"  # type: ignore[union-attr]
    assert fired == ["Unattended"]
    assert modes.selected == "unattended"

    await modes.select(OBO_MODE_ID)
    assert mode.calls == ["on", "off"]
    assert seam.mode == OBO_MODE and (await seam()).token == "obo-tok"  # type: ignore[union-attr]
    assert fired == ["Unattended", OBO_MODE]


async def test_forget_reverts_to_obo_when_that_mode_was_selected() -> None:
    modes, seam, _ = _modes()
    mode = FakeMode()
    modes.register(mode)
    await modes.select("unattended")
    await modes.forget("unattended")
    assert mode.calls == ["on", "forget"]
    assert seam.mode == OBO_MODE and modes.selected == OBO_MODE_ID
    with pytest.raises(LookupError):
        await modes.forget("obo")


def _pg_store(
    conn: psycopg.AsyncConnection, key: str = "v1:k-122"
) -> PostgresTerminalAuthModeStore:
    active, _, hmac_keys = derive_keyring(key)
    return PostgresTerminalAuthModeStore(conn, hmac_keys=hmac_keys, active_hmac_key_id=active)


async def test_mode_choice_persists_across_a_restart(db_conn: psycopg.AsyncConnection) -> None:
    modes, _, _ = _modes(_pg_store(db_conn))
    modes.register(FakeMode())
    await modes.select("unattended")

    # "Restart": new seam, new controller, new plugin instance, same Lakebase row.
    reborn, seam, _ = _modes(_pg_store(db_conn))
    mode = FakeMode()
    reborn.register(mode)
    await reborn.restore()
    assert mode.calls == ["resume"]
    assert seam.mode == "Unattended" and reborn.selected == "unattended"

    await reborn.select(OBO_MODE_ID)
    again, seam2, _ = _modes(_pg_store(db_conn))
    m2 = FakeMode()
    again.register(m2)
    await again.restore()
    assert m2.calls == [] and seam2.mode == OBO_MODE


async def test_tampered_or_orphaned_rows_fail_closed_to_obo(
    db_conn: psycopg.AsyncConnection,
) -> None:
    modes, _, _ = _modes(_pg_store(db_conn))
    modes.register(FakeMode())
    await modes.select("unattended")

    # Plugin absent (e.g. a Marketplace build reading the same DB): persisted choice ignored.
    orphan, seam, _ = _modes(_pg_store(db_conn))
    await orphan.restore()
    assert seam.mode == OBO_MODE

    # A row written without the HMAC key is rejected.
    await db_conn.execute("UPDATE codaf.terminal_auth_mode SET row_hmac = 'v1:deadbeef'")
    tampered, seam2, _ = _modes(_pg_store(db_conn))
    mode = FakeMode()
    tampered.register(mode)
    await tampered.restore()
    assert mode.calls == [] and seam2.mode == OBO_MODE

    # A different key ring cannot vouch for the row either.
    await modes.select("unattended")
    foreign, seam3, _ = _modes(_pg_store(db_conn, key="v1:other-key"))
    m3 = FakeMode()
    foreign.register(m3)
    await foreign.restore()
    assert m3.calls == [] and seam3.mode == OBO_MODE


async def test_live_databases_at_v4_gain_the_table_on_upgrade(
    db_conn: psycopg.AsyncConnection,
) -> None:
    from codaf.db.migrations import run_migrations

    await db_conn.execute("DROP TABLE codaf.terminal_auth_mode")
    await db_conn.execute("DELETE FROM codaf.schema_migrations WHERE version >= 5")
    await run_migrations(db_conn)
    modes, _, _ = _modes(_pg_store(db_conn))
    modes.register(FakeMode())
    await modes.select("unattended")
    assert await _pg_store(db_conn).get(OWNER) == "unattended"


async def test_off_must_persist_or_the_owner_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review H2: a swallowed OFF write would resurrect the plugin mode on the next boot."""
    from codaf.terminal.auth_modes import TerminalAuthModeError

    class FlakyStore(InMemoryTerminalAuthModeStore):
        def __init__(self, fail_obo_times: int) -> None:
            super().__init__()
            self.fail_obo_times = fail_obo_times

        async def set(self, owner_user: str, mode_id: str) -> None:
            if mode_id == "obo" and self.fail_obo_times > 0:
                self.fail_obo_times -= 1
                raise OSError("Lakebase blip")
            await super().set(owner_user, mode_id)

    # A transient blip is retried and OFF sticks.
    store = FlakyStore(fail_obo_times=2)
    modes, seam, _ = _modes(store)
    modes.register(FakeMode())
    await modes.select("unattended")
    await modes.select(OBO_MODE_ID)
    assert await store.get(OWNER) == "obo"

    # A persistent failure still reverts the live seam at once but reports the problem.
    store2 = FlakyStore(fail_obo_times=99)
    modes2, seam2, _ = _modes(store2)
    modes2.register(FakeMode())
    await modes2.select("unattended")
    with pytest.raises(TerminalAuthModeError, match="couldn't be saved"):
        await modes2.select(OBO_MODE_ID)
    assert seam2.mode == OBO_MODE
