"""TDD: the neutral `/api/terminal/auth-mode` routes and the status knob (#122).

ON, OFF and Forget are mutating POSTs, so the default-deny WebAuthn middleware gates all three.
With no plugin installed there is no knob and the routes answer 404.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore
from codaf.terminal.auth_modes import (
    InMemoryTerminalAuthModeStore,
    TerminalAuthModeError,
    TerminalAuthModes,
)
from codaf.terminal.bearer_source import Bearer, TerminalBearerSource
from codaf.terminal.ug_wiring import UgTerminalProvisioner

WS = "https://ws-122.cloud.databricks.com"
MD_URL = "http://127.0.0.1:1/secret/"
OWNER = "owner-122"


async def _obo() -> Bearer:
    return Bearer(token="obo-tok", expires_on=2_000_000_000)


async def _alt() -> Bearer:
    return Bearer(token="alt-tok", expires_on=2_000_000_000, origin="broker")


class FakeMode:
    mode_id = "unattended"
    label = "Unattended"

    def __init__(self, *, fail_on: bool = False) -> None:
        self.calls: list[str] = []
        self.fail_on = fail_on
        self.controller: TerminalAuthModes | None = None

    def bind(self, controller: TerminalAuthModes) -> None:
        self.controller = controller

    async def knob_status(self) -> dict[str, Any]:
        return {"state": "active" if self.calls[-1:] == ["on"] else "off"}

    async def turn_on(self) -> None:
        self.calls.append("on")
        if self.fail_on:
            raise TerminalAuthModeError("Sign-in isn't configured on this app.")
        assert self.controller is not None
        await self.controller.activate(self.mode_id, _alt, scopes=("ai-gateway",))

    async def turn_off(self) -> None:
        self.calls.append("off")

    async def forget(self) -> None:
        self.calls.append("forget")

    async def resume(self) -> None:
        self.calls.append("resume")


def _wire(app: Any, tmp_path: Path, mode: FakeMode | None) -> TerminalBearerSource:
    seam = TerminalBearerSource(_obo)
    modes = TerminalAuthModes(
        seam, obo_source=_obo, store=InMemoryTerminalAuthModeStore(), owner_user=OWNER
    )
    if mode is not None:
        modes.register(mode)
        app.state.terminal_auth_modes = modes
    app.state.ug_provisioner = UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=tmp_path,
        metadata_service_url=MD_URL,
        bearer_source=seam,
        auth_modes=modes if mode is not None else None,
    )
    return seam


async def test_on_off_and_forget_all_require_webauthn_step_up(tmp_path: Path) -> None:
    cfg = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": OWNER,
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_REQUIRE_WEBAUTHN": "true",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
            "CODAF_PEER_POLICY": "off",
            "CODAF_ENABLE_TERMINAL": "true",
        }
    )
    app = create_main_app(
        settings=cfg, webauthn_store=InMemoryWebAuthnStore(), broker=FakeCredentialBroker()
    )
    mode = FakeMode()
    seam = _wire(app, tmp_path, mode)
    hdrs = {
        "X-Forwarded-User": OWNER,
        "Origin": "https://codaf.cloud.databricksapps.com",
        "X-CoDAF-CSRF": issue_csrf_token(cfg.csrf_secret, OWNER),
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(
        transport=transport, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        for path, body in (
            ("/api/terminal/auth-mode", {"mode": "unattended"}),
            ("/api/terminal/auth-mode", {"mode": "obo"}),
            ("/api/terminal/auth-mode/forget", {"mode": "unattended"}),
        ):
            r = await client.post(path, json=body, headers=hdrs)
            assert r.status_code == 403, (path, body, r.text)
            assert "WebAuthn" in r.json()["detail"]
    assert mode.calls == []
    assert seam.mode == "OBO"


def _dev_app() -> Any:
    cfg = load_settings(
        {"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": OWNER, "CODAF_ENABLE_TERMINAL": "true"}
    )
    app = create_main_app(
        settings=cfg, webauthn_store=InMemoryWebAuthnStore(), broker=FakeCredentialBroker()
    )
    hdrs = {
        "X-Forwarded-User": OWNER,
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": issue_csrf_token(cfg.csrf_secret, OWNER),
    }
    return app, hdrs


async def _client(app: Any) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost:8000")


async def test_no_plugin_no_knob_and_routes_404(tmp_path: Path) -> None:
    app, hdrs = _dev_app()
    _wire(app, tmp_path, None)
    async with await _client(app) as client:
        st = (await client.get("/api/terminal/ug/status", headers=hdrs)).json()
        assert st["auth"]["mode"] == "OBO"
        assert st["auth"].get("knob") is None
        r = await client.post("/api/terminal/auth-mode", json={"mode": "obo"}, headers=hdrs)
        assert r.status_code == 404


async def test_select_forget_and_status_round_trip(tmp_path: Path) -> None:
    app, hdrs = _dev_app()
    mode = FakeMode()
    seam = _wire(app, tmp_path, mode)
    async with await _client(app) as client:
        knob = (await client.get("/api/terminal/ug/status", headers=hdrs)).json()["auth"]["knob"]
        assert knob["selected"] == "obo"
        assert [o["label"] for o in knob["options"]] == ["OBO", "Unattended"]

        r = await client.post("/api/terminal/auth-mode", json={"mode": "unattended"}, headers=hdrs)
        assert r.status_code == 200, r.text
        auth = r.json()["auth"]
        assert auth["mode"] == "Unattended" and auth["origin"] == "broker"
        assert auth["knob"]["selected"] == "unattended"
        assert seam.mode == "Unattended"

        r = await client.post("/api/terminal/auth-mode", json={"mode": "obo"}, headers=hdrs)
        assert r.status_code == 200
        assert r.json()["auth"]["mode"] == "OBO" and seam.mode == "OBO"

        r = await client.post(
            "/api/terminal/auth-mode/forget", json={"mode": "unattended"}, headers=hdrs
        )
        assert r.status_code == 200
        assert mode.calls == ["on", "off", "forget"]

        for bad in ({"mode": "nope"}, {"mode": "../x"}, {"mode": "obo", "extra": 1}):
            r = await client.post("/api/terminal/auth-mode", json=bad, headers=hdrs)
            assert r.status_code in {404, 422}, bad


async def test_plugin_errors_surface_as_a_calm_409(tmp_path: Path) -> None:
    app, hdrs = _dev_app()
    _wire(app, tmp_path, FakeMode(fail_on=True))
    async with await _client(app) as client:
        r = await client.post("/api/terminal/auth-mode", json={"mode": "unattended"}, headers=hdrs)
        assert r.status_code == 409
        assert r.json()["detail"] == "Sign-in isn't configured on this app."


async def test_opt_in_passkey_mode_still_demands_a_passkey_for_on_and_forget(
    tmp_path: Path,
) -> None:
    """Review M1: with CODAF_REQUIRE_WEBAUTHN=false and no passkey enrolled the middleware lets
    mutations through; an unattended credential mode must still require a real step-up."""
    cfg = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": OWNER,
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_REQUIRE_WEBAUTHN": "false",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
            "CODAF_PEER_POLICY": "off",
            "CODAF_ENABLE_TERMINAL": "true",
        }
    )
    app = create_main_app(
        settings=cfg, webauthn_store=InMemoryWebAuthnStore(), broker=FakeCredentialBroker()
    )
    app.state.process_hardened = True
    mode = FakeMode()
    seam = _wire(app, tmp_path, mode)
    hdrs = {
        "X-Forwarded-User": OWNER,
        "Origin": "https://codaf.cloud.databricksapps.com",
        "X-CoDAF-CSRF": issue_csrf_token(cfg.csrf_secret, OWNER),
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(
        transport=transport, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        on = await client.post("/api/terminal/auth-mode", json={"mode": "unattended"}, headers=hdrs)
        assert on.status_code == 403 and "passkey" in on.json()["detail"].lower()
        forget = await client.post(
            "/api/terminal/auth-mode/forget", json={"mode": "unattended"}, headers=hdrs
        )
        assert forget.status_code == 403
        off = await client.post("/api/terminal/auth-mode", json={"mode": "obo"}, headers=hdrs)
        assert off.status_code == 200  # turning the risk OFF never needs a passkey
    assert mode.calls == ["off"] and seam.mode == "OBO"
