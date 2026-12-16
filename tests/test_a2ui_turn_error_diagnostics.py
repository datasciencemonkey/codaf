"""Tests for structured A2UI background-turn error logging and safe user diagnostics."""

from __future__ import annotations

import asyncio
import logging

import httpx
import psycopg
import pytest
from httpx import ASGITransport, AsyncClient

from codaf.a2ui.engine import A2UIEngine
from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.genie.client import GenieAuthRequiredError, GenieOneClient
from codaf.protocols import InMemoryWebAuthnStore

BASE_URL = "http://localhost:8000"
OWNER = "owner@databricks.com"


async def test_background_turn_logs_traceback_and_surfaces_safe_http_status(
    db_conn: psycopg.AsyncConnection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Turn failures must log to codaf.api.a2ui and return safe diagnostics without leaking secrets."""
    secret_sentinel = "dapi_super_secret_token_never_echo"

    def _failing_genie(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text=f"Forbidden for {secret_sentinel}")

    genie = GenieOneClient(
        conn=db_conn,
        workspace_host="https://fevm-serverless-9cefok.cloud.databricks.com",
        transport=httpx.MockTransport(_failing_genie),
    )
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": OWNER})
    app = create_main_app(settings=settings, webauthn_store=InMemoryWebAuthnStore())
    app.state.db_conn = db_conn
    app.state.a2ui_engine = A2UIEngine(workspace_host=settings.app_host, db=db_conn)
    app.state.genie_client = genie

    with caplog.at_level(logging.ERROR, logger="codaf.api.a2ui"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client:
            me = await client.get("/api/me", headers={"X-Forwarded-User": OWNER})
            csrf = me.json()["csrf_token"]
            resp = await client.post(
                "/api/a2ui/turn",
                headers={
                    "X-Forwarded-User": OWNER,
                    "Origin": BASE_URL,
                    "X-CoDAF-CSRF": csrf,
                    "X-Forwarded-Access-Token": "obo-tok",
                },
                json={
                    "mode": "ask_genie",
                    "prompt": "What's on my calendar today",
                    "async_mode": True,
                },
            )
            assert resp.status_code == 202
            stream_url = resp.json()["stream_url"]
            sse = await client.get(stream_url, headers={"X-Forwarded-User": OWNER})
            assert sse.status_code == 200
            tasks = list(getattr(app.state, "a2ui_turn_tasks", ()))
            if tasks:
                await asyncio.gather(*tasks)

    # 1. Traceback logged to app logs
    assert any("A2UI background turn failed" in rec.getMessage() for rec in caplog.records)
    # 2. Safe actionable HTTP status shown to user, NEVER raw secret body
    assert "403" in sse.text
    assert secret_sentinel not in sse.text
    # 3. Retry button preserves mode
    assert '"mode":"ask_genie"' in sse.text


def test_safe_turn_error_message_classifications() -> None:
    from codaf.api.a2ui import _safe_turn_error_message

    auth_msg = _safe_turn_error_message(GenieAuthRequiredError("token missing"), "ask_genie")
    assert "SSO" in auth_msg or "sign in" in auth_msg.lower()

    timeout_msg = _safe_turn_error_message(httpx.ReadTimeout("timed out"), "ask_genie")
    assert "timed out" in timeout_msg.lower()

    db_msg = _safe_turn_error_message(
        psycopg.errors.UndefinedColumn('column "genie_conversation_id" does not exist'),
        "ask_genie",
    )
    assert "Database error" in db_msg
    assert "UndefinedColumn" in db_msg
    assert "genie_conversation_id" not in db_msg  # never leak schema internals
