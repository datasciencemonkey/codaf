"""TDD: one truthful Browser Terminal readiness signal (#126) and the disabled terminal (#128)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from codaf.terminal.auth_modes import InMemoryTerminalAuthModeStore, TerminalAuthModes
from codaf.terminal.bearer_source import Bearer, TerminalBearerSource
from codaf.terminal.ug_wiring import UgTerminalProvisioner

WS = "https://ws-126.cloud.databricks.com"


def _exe(path: Path, body: str = "#!/bin/sh\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class _Runner:
    async def __call__(
        self, argv: list[str], env: dict[str, str], _timeout: float
    ) -> tuple[int, str, str]:
        if argv[-1] == "--version":
            return (0, "Databricks CLI v1.31.0" if "databricks" in argv[0] else "0.2.5", "")
        return (0, "", "")


class _Switch:
    """A bearer source the test turns on and off."""

    def __init__(self, serving: bool = True) -> None:
        self.serving = serving

    async def __call__(self) -> Bearer | None:
        if not self.serving:
            return None
        return Bearer(token="fake-126", expires_on=2_000_000_000, origin="obo")


class _Mode:
    """A plugin-style unattended mode whose knob state the test sets."""

    mode_id = "unattended"
    label = "Unattended"

    def __init__(self) -> None:
        self.state = "off"
        self.badge = "Off · agents use your browser session"

    def bind(self, controller: TerminalAuthModes) -> None:
        self.controller = controller

    async def knob_status(self) -> dict[str, Any]:
        return {"state": self.state, "badge": self.badge}

    async def turn_on(self) -> None: ...

    async def turn_off(self) -> None: ...

    async def forget(self) -> None: ...

    async def resume(self) -> None: ...


async def _never() -> Bearer | None:
    return None


def _prov(
    tmp_path: Path,
    *,
    agents: tuple[str, ...] = ("claude", "codex"),
    serving: bool = True,
    with_mode: bool = False,
) -> tuple[UgTerminalProvisioner, _Switch, Any]:
    home = tmp_path / "home"
    sys_dir = tmp_path / "sys"
    _exe(home / ".local" / "bin" / "ug")
    _exe(sys_dir / "databricks")
    for name in agents:
        _exe(sys_dir / name)
    switch = _Switch(serving)
    seam = TerminalBearerSource(switch)
    modes = None
    mode = None
    if with_mode:
        modes = TerminalAuthModes(
            seam, obo_source=switch, store=InMemoryTerminalAuthModeStore(), owner_user="o"
        )
        mode = _Mode()
        modes.register(mode)
    prov = UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=home,
        metadata_service_url="http://127.0.0.1:9/fake-path",
        bearer_source=seam,
        auth_modes=modes,
        search_path=str(sys_dir),
        runner=_Runner(),
        agent_fallbacks={},
        bearer_probe=lambda: _probe(switch),
    )
    prov._configured = True  # `ug configure` already ran in an earlier session
    return prov, switch, (modes, mode, seam)


async def _probe(switch: _Switch) -> bool:
    return (await switch()) is not None


async def test_ready_only_while_the_selected_mode_serves_a_bearer(tmp_path: Path) -> None:
    prov, switch, _ = _prov(tmp_path)
    st = await prov.status()
    assert st["phase"] == "ready"
    assert st["auth"]["ready"] is True

    switch.serving = False  # e.g. the OBO token aged out with nobody at the browser
    st = await prov.status()
    assert st["phase"] == "awaiting_session"
    assert st["auth"]["ready"] is False
    assert st["bearer_ready"] is False
    assert st["auth"]["paused"] is False


async def test_paused_plugin_mode_reads_paused_not_waiting(tmp_path: Path) -> None:
    prov, switch, (modes, mode, seam) = _prov(tmp_path, with_mode=True)
    # The plugin mode is selected, its session ended: it serves nothing until a re-login
    await modes.activate("unattended", _never, scopes=())
    mode.state = "paused_auth"
    st = await prov.status()
    assert st["phase"] == "paused_auth"
    assert st["auth"]["paused"] is True
    assert st["auth"]["ready"] is False

    # A plugin mode that is merely off never claims paused
    mode.state = "off"
    await modes.revert_to_obo()
    switch.serving = False
    st = await prov.status()
    assert st["phase"] == "awaiting_session"
    assert st["auth"]["paused"] is False


async def test_paused_wins_over_a_deferred_configure(tmp_path: Path) -> None:
    prov, _switch, (modes, mode, _seam) = _prov(tmp_path, with_mode=True)
    prov._configured = False
    prov._awaiting_bearer = True
    await modes.activate("unattended", _never, scopes=())
    mode.state = "paused_auth"
    assert (await prov.status())["phase"] == "paused_auth"


def _alt_option(st: dict[str, Any]) -> dict[str, Any]:
    return next(o for o in st["auth"]["knob"]["options"] if o["id"] != "obo")


async def test_on_badge_claims_agents_only_when_an_agent_is_installed(tmp_path: Path) -> None:
    prov, _switch, (_modes, mode, _seam) = _prov(tmp_path, agents=(), with_mode=True)
    mode.state = "active"
    mode.badge = "On · agents keep running while you're away"
    badge = _alt_option(await prov.status())["badge"]
    assert "agent" not in badge.lower()
    assert badge.startswith("On · ")

    mode.state = "off"
    mode.badge = "Off · agents use your browser session"
    badge = _alt_option(await prov.status())["badge"]
    assert "agent" not in badge.lower()
    assert badge.startswith("Off · ")

    # Other states keep the plugin's own copy
    mode.state = "paused_auth"
    mode.badge = "Paused · Databricks needs you to sign in again"
    assert _alt_option(await prov.status())["badge"] == mode.badge


async def test_on_badge_keeps_plugin_copy_once_claude_or_codex_is_installed(
    tmp_path: Path,
) -> None:
    prov, _switch, (_modes, mode, _seam) = _prov(tmp_path, agents=("codex",), with_mode=True)
    mode.state = "active"
    mode.badge = "On · agents keep running while you're away"
    assert _alt_option(await prov.status())["badge"] == mode.badge


async def test_disabled_terminal_reports_phase_disabled_without_probing(tmp_path: Path) -> None:
    import httpx

    from codaf.app import create_main_app
    from codaf.auth.middleware import issue_csrf_token
    from codaf.config import load_settings
    from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore

    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "owner-128",
            "CODAF_ENABLE_TERMINAL": "false",
        }
    )
    app = create_main_app(
        settings=settings, webauthn_store=InMemoryWebAuthnStore(), broker=FakeCredentialBroker()
    )
    headers = {
        "X-Forwarded-User": "owner-128",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": issue_csrf_token(settings.csrf_secret, settings.owner_user),
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        st = (await client.get("/api/terminal/ug/status", headers=headers)).json()
        assert st["phase"] == "disabled"
        assert st["enabled"] is False
        assert st["auth"] is None and st["error"] is None
        assert st["installed"] is False and st["configured"] is False
        # Read-only status never builds a provisioner (no binary probes) for a disabled terminal
        assert getattr(app.state, "ug_provisioner", None) is None

        # The guarded actions still refuse, with an admin-facing sentence (no env-var jargon)
        res = await client.post("/api/terminal/ug/setup", json={}, headers=headers)
        assert res.status_code == 503
        detail = res.json()["detail"]
        assert "enable_terminal" in detail and "CODAF_ENABLE_TERMINAL" not in detail
        res = await client.post("/api/terminal/sessions", json={}, headers=headers)
        assert res.status_code == 503


async def test_paused_wins_over_idle_when_agents_were_never_set_up(tmp_path: Path) -> None:
    prov, _switch, (modes, mode, _seam) = _prov(tmp_path, agents=(), with_mode=True)
    prov._configured = False
    await modes.activate("unattended", _never, scopes=())
    mode.state = "paused_auth"
    st = await prov.status()
    assert st["phase"] == "paused_auth"
    assert st["components"]["claude"]["ready"] is False  # the bar still offers Set up


async def test_paused_outranks_a_stored_setup_error_so_pill_and_auth_line_agree(
    tmp_path: Path,
) -> None:
    prov, _switch, (modes, mode, _seam) = _prov(tmp_path, with_mode=True)
    prov._last_error = "Couldn't install Codex. Retry; details are in the app logs."
    await modes.activate("unattended", _never, scopes=())
    mode.state = "paused_auth"
    st = await prov.status()
    assert st["phase"] == "paused_auth" and st["auth"]["paused"] is True
    assert st["error"]  # still reported, so the bar can show it next to Retry


async def test_paused_error_copy_never_claims_agents_when_none_installed(tmp_path: Path) -> None:
    prov, _switch, (_modes, mode, _seam) = _prov(tmp_path, agents=(), with_mode=True)
    mode.state = "paused_auth"
    mode.badge = "Paused · Databricks needs you to sign in again"

    async def _status() -> dict[str, Any]:
        return {
            "state": "paused_auth",
            "badge": mode.badge,
            "error": "Databricks ended the session. Sign in again to keep agents going.",
        }

    mode.knob_status = _status  # type: ignore[method-assign]
    opt = _alt_option(await prov.status())
    assert "agent" not in opt["error"].lower() and "Sign in again" in opt["error"]
