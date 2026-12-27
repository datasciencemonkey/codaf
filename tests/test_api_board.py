"""TDD tests for the auto-registered /api/factories and /api/preferences routers."""

from __future__ import annotations

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"


def _dev_settings():
    return load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                          "CODAF_OWNER_USER": "owner-42"})


async def test_factories_and_preferences_routers_end_to_end_on_real_postgres(
    db_conn: psycopg.AsyncConnection,
) -> None:
    settings = _dev_settings()
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn

    assert "factories" in app.state.mounted_routers
    assert "preferences" in app.state.mounted_routers

    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": csrf,
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))

    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        # 1. Create factory via /api/factories
        f_resp = await client.post(
            "/api/factories",
            json={
                "factory_id": "codaf-core",
                "team_id": "default",
                "name": "CoDAF Core",
                "config": {
                    "intent": "Build CoDAF",
                    "repo": "datasciencemonkey/codaf",
                    "default_branch": "main",
                    "skills": ["superpowers"],
                    "execution_target": "sandbox",
                    # #257: out of the contract; an old client that sends it is not refused
                    "mcp_services": "anything",
                },
            },
            headers=headers,
        )
        assert f_resp.status_code == 200
        assert f_resp.json()["config_version"] == 1
        assert "mcp_services" not in f_resp.json()["config"]  # never stored

        listed = await client.get("/api/factories", headers=headers)
        assert listed.status_code == 200
        assert len(listed.json()["factories"]) == 1

        # 2. Suggest quarantined preference -> activate -> promote to global
        sug = await client.post(
            "/api/preferences/suggest",
            json={
                "team_id": "default",
                "factory_id": "codaf-core",
                "pref_key": "testing",
                "value_text": "Use real pgserver Postgres",
                "raw_signal": "no sqlite shims",
                "source_type": "human_prefer",
            },
            headers=headers,
        )
        assert sug.status_code == 200
        pref_id = sug.json()["pref_id"]
        assert sug.json()["status"] == "quarantined"

        act = await client.post(f"/api/preferences/{pref_id}/activate", headers=headers)
        assert act.status_code == 200
        assert act.json()["status"] == "active"

        prom = await client.post(f"/api/preferences/{pref_id}/promote", headers=headers)
        assert prom.status_code == 200
        assert prom.json()["scope"] == "global"


async def test_a_factory_naming_the_removed_in_app_target_gets_a_clear_422(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#205: every run goes to a Sandbox. The old UI may still send in_app; it is refused."""
    settings = _dev_settings()
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_conn = db_conn
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": issue_csrf_token(settings.csrf_secret, settings.owner_user),
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        resp = await client.post(
            "/api/factories",
            json={
                "factory_id": "legacy",
                "name": "Legacy",
                "config": {"intent": "x", "repo": "o/r", "execution_target": "in_app"},
            },
            headers=headers,
        )
        assert resp.status_code == 422
        assert "in_app" in resp.json()["detail"] and "Sandbox" in resp.json()["detail"]
        listed = await client.get("/api/factories", headers=headers)
        assert listed.json()["factories"] == []
