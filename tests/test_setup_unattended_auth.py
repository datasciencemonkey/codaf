"""TDD: /api/setup/status reports the locally checkable unattended-auth prerequisites (#127).

Setup & Auth uses this to show which DAB var is missing without contacting the IdP. Core stays
neutral: the block names config, never a plugin.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import httpx

from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore


async def _status(**overrides: Any) -> dict[str, Any]:
    modes = overrides.pop("terminal_auth_modes", None)
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-127"})
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    app.state.settings = dataclasses.replace(settings, **overrides)
    if modes is not None:
        app.state.terminal_auth_modes = modes
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        r = await client.get("/api/setup/status", headers={"X-Forwarded-User": "owner-127"})
    assert r.status_code == 200
    return r.json()


async def test_marketplace_defaults_report_every_unattended_prerequisite_unset() -> None:
    body = await _status()
    assert body["unattended_auth"] == {
        "build_variant": "marketplace",
        "plugin_paths": [],
        "plugin_mode_loaded": False,
        "offline_oauth_enabled": False,
        "oauth_client_configured": False,
    }


async def test_dev_deploy_with_offline_oauth_reports_each_prerequisite_set() -> None:
    class _Modes:
        has_modes = True

    body = await _status(
        build_variant="dev",
        auth_plugin_paths=("extras/some_plugin",),
        enable_offline_oauth=True,
        oauth_client_id="custom-app-id",
        terminal_auth_modes=_Modes(),
    )
    block = body["unattended_auth"]
    assert block == {
        "build_variant": "dev",
        "plugin_paths": ["extras/some_plugin"],
        "plugin_mode_loaded": True,
        "offline_oauth_enabled": True,
        "oauth_client_configured": True,
    }
    assert "custom-app-id" not in json.dumps(body)  # a yes/no, never the client id itself
