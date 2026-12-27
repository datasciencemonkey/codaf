"""The Browser Terminal is off by default (Marketplace and every DAB target): what that guarantees.

Not terminal-marked on purpose, so the default run keeps guarding the shipped default while the
terminal feature tests (`-m terminal`) stay opt-in (#160).
"""

from __future__ import annotations

from pathlib import Path

import psycopg

from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.runtime import bootstrap_runtime

WS = "https://ws-121.cloud.databricks.com"


def _settings_off(tmp_path: Path) -> object:
    return load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_DEVELOPER_MODE": "true",
            "CODAF_OWNER_USER": "owner-121",
            "CODAF_APP_HOST": "127.0.0.1:1",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
            "CODAF_ENABLE_TERMINAL": "false",
        }
    )


async def test_terminal_off_means_no_metadata_service(pg_dsn: str, tmp_path: Path) -> None:
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
    async with bootstrap_runtime(
        _settings_off(tmp_path),  # type: ignore[arg-type]
        dsn=pg_dsn,
        workspace_host=WS,
        cred_key="v1:test-key-121",
        broker_override=FakeCredentialBroker(),
    ) as rt:
        assert rt.parts["developer"].metadata_service is None
        assert rt.parts["developer"].bearer_sidecar is None


async def test_disabled_terminal_reports_phase_disabled_without_probing(tmp_path: Path) -> None:
    import httpx

    from codaf.app import create_main_app
    from codaf.auth.middleware import issue_csrf_token
    from codaf.config import load_settings
    from codaf.protocols import FakeCredentialBroker

    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_DEVELOPER_MODE": "true",
            "CODAF_OWNER_USER": "owner-128",
            "CODAF_ENABLE_TERMINAL": "false",
        }
    )
    app = create_main_app(
        settings=settings, broker=FakeCredentialBroker()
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
