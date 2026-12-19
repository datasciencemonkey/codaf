"""TDD: one truthful Browser Terminal readiness signal (#126) and the disabled terminal (#128)."""

from __future__ import annotations

from pathlib import Path

import pytest

from codaf.terminal.bearer_source import Bearer, TerminalBearerSource
from codaf.terminal.ug_wiring import UgTerminalProvisioner

pytestmark = pytest.mark.terminal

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


def _prov(
    tmp_path: Path,
    *,
    agents: tuple[str, ...] = ("claude", "codex"),
    serving: bool = True,
) -> tuple[UgTerminalProvisioner, _Switch]:
    home = tmp_path / "home"
    sys_dir = tmp_path / "sys"
    _exe(home / ".local" / "bin" / "ug")
    _exe(sys_dir / "databricks")
    for name in agents:
        _exe(sys_dir / name)
    switch = _Switch(serving)
    seam = TerminalBearerSource(switch)
    prov = UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=home,
        metadata_service_url="http://127.0.0.1:9/fake-path",
        bearer_source=seam,
        search_path=str(sys_dir),
        runner=_Runner(),
        agent_fallbacks={},
        bearer_probe=lambda: _probe(switch),
    )
    prov._configured = True  # `ug configure` already ran in an earlier session
    return prov, switch


async def _probe(switch: _Switch) -> bool:
    return (await switch()) is not None


async def test_ready_only_while_the_seam_serves_a_bearer(tmp_path: Path) -> None:
    prov, switch = _prov(tmp_path)
    st = await prov.status()
    assert st["phase"] == "ready"
    assert st["auth"]["ready"] is True

    switch.serving = False  # e.g. the OBO token aged out with nobody at the browser
    st = await prov.status()
    assert st["phase"] == "awaiting_session"
    assert st["auth"]["ready"] is False
    assert st["bearer_ready"] is False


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
