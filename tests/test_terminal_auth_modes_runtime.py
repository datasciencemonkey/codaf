"""TDD: bootstrap_runtime starts auth plugins with a neutral context, restores the mode (#122)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg
import pytest

from codaf import runtime as runtime_mod
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.runtime import bootstrap_runtime
from codaf.terminal.auth_modes import TerminalAuthModes
from codaf.terminal.bearer_source import Bearer

WS = "https://ws-122.cloud.databricks.com"


async def _alt() -> Bearer:
    return Bearer(token="alt", expires_on=2_000_000_000, origin="broker")


class FakeMode:
    mode_id = "unattended"
    label = "Unattended"

    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.controller: TerminalAuthModes | None = None

    def bind(self, controller: TerminalAuthModes) -> None:
        self.controller = controller

    async def knob_status(self) -> dict[str, Any]:
        return {"state": "off"}

    async def turn_on(self) -> None:
        assert self.controller is not None
        await self.controller.activate(self.mode_id, _alt, scopes=())

    async def turn_off(self) -> None:
        self.log.append("off")

    async def forget(self) -> None:
        pass

    async def resume(self) -> None:
        self.log.append("resume")
        assert self.controller is not None
        await self.controller.activate(self.mode_id, _alt, scopes=())


class FakePlugin:
    name = "fake"

    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.ctx: Any = None

    async def start(self, ctx: Any) -> None:
        self.ctx = ctx
        self.log.append("start")
        assert ctx.terminal_modes is not None
        ctx.terminal_modes.register(FakeMode(self.log))

    async def aclose(self) -> None:
        self.log.append("aclose")


class ExplodingPlugin:
    name = "boom"

    async def start(self, ctx: Any) -> None:
        raise RuntimeError("plugin bug")


def _settings(tmp_path: Path, *, terminal: bool = True) -> Any:
    return load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "owner-122",
            "CODAF_APP_HOST": "127.0.0.1:1",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
            "CODAF_ENABLE_TERMINAL": "true" if terminal else "false",
            "CODAF_BUILD_VARIANT": "dev",
        }
    )


async def _boot(tmp_path: Path, pg_dsn: str, **kw: Any) -> Any:
    return bootstrap_runtime(
        _settings(tmp_path, **kw),
        dsn=pg_dsn,
        workspace_host=WS,
        cred_key="v1:test-key-122",
        broker_override=FakeCredentialBroker(state="UNAUTHENTICATED"),
    )


async def test_plugins_get_a_neutral_context_and_the_choice_survives_a_reboot(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
    log: list[str] = []
    plugin = FakePlugin(log)
    monkeypatch.setattr(
        runtime_mod,
        "load_auth_plugins",
        lambda variant, plugin_paths=(): [("fake", plugin), ("boom", ExplodingPlugin())],
    )

    class _App:
        class state:  # noqa: N801
            pass

    async with await _boot(tmp_path, pg_dsn) as rt:
        assert rt.terminal_auth_modes is not None
        ctx = plugin.ctx
        assert ctx.broker is rt.broker and ctx.cred_store is rt.cred_store
        assert ctx.workspace_host == WS and ctx.settings.owner_user == "owner-122"
        main, path_a = _App(), _App()
        rt.attach_to(main, path_a)
        assert main.state.terminal_auth_modes is rt.terminal_auth_modes
        assert rt.ug_provisioner is not None and rt.ug_provisioner.auth_modes is not None
        await rt.terminal_auth_modes.select("unattended")
        assert rt.terminal_bearer_source.mode == "Unattended"
    assert log == ["start", "aclose"]

    log.clear()
    async with await _boot(tmp_path, pg_dsn) as rt2:
        assert log == ["start", "resume"]
        assert rt2.terminal_bearer_source.mode == "Unattended"
        assert (await rt2.terminal_bearer_source()).token == "alt"


async def test_without_plugins_there_is_no_mode_controller_on_the_app(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime_mod, "load_auth_plugins", lambda variant, plugin_paths=(): [])
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")

    class _App:
        class state:  # noqa: N801
            pass

    async with await _boot(tmp_path, pg_dsn) as rt:
        main, path_a = _App(), _App()
        rt.attach_to(main, path_a)
        assert getattr(main.state, "terminal_auth_modes", None) is None
        assert rt.terminal_bearer_source.mode == "OBO"
        status = await rt.ug_provisioner.status()
        assert status["auth"]["knob"] is None


async def test_off_means_obo_only_once_a_plugin_offers_an_unattended_mode(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review C1: OBO's broker fallback would keep serving the plugin's credential after OFF."""
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
    live_broker = FakeCredentialBroker(token="refresh-token-derived", state="RUNNING")

    def _boot_with(plugins: list[Any]) -> Any:
        monkeypatch.setattr(
            runtime_mod, "load_auth_plugins", lambda variant, plugin_paths=(): plugins
        )
        return bootstrap_runtime(
            _settings(tmp_path),
            dsn=pg_dsn,
            workspace_host=WS,
            cred_key="v1:test-key-122",
            broker_override=live_broker,
        )

    # No plugin (Marketplace shape): #121's OBO -> broker fallback is unchanged.
    async with _boot_with([]) as rt:
        bearer = await rt.terminal_bearer_source()
        assert bearer is not None and bearer.origin == "broker"

    log: list[str] = []
    async with _boot_with([("fake", FakePlugin(log))]) as rt:
        assert await rt.terminal_bearer_source() is None  # OBO, no OBO token yet: nothing
        await rt.terminal_auth_modes.select("unattended")
        assert (await rt.terminal_bearer_source()).token == "alt"  # type: ignore[union-attr]
        await rt.terminal_auth_modes.select("obo")
        assert await rt.terminal_bearer_source() is None
        rt.obo_token_cache.update("owner-obo")
        assert (await rt.terminal_bearer_source()).token == "owner-obo"  # type: ignore[union-attr]

    async with _boot_with([("fake", FakePlugin(log))]) as rt:  # restart with obo persisted
        assert await rt.terminal_bearer_source() is None
