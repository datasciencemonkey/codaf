"""Regression tests for upgrading a pre-V4 (v1-v3) Lakebase database to V4 (#112)."""

from __future__ import annotations

import asyncio
import json

import httpx
import psycopg
from httpx import ASGITransport, AsyncClient

from codaf.a2ui.engine import A2UIEngine
from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.db.migrations import SCHEMA_SQL, VERSIONED_MIGRATIONS, run_migrations
from codaf.genie.client import GenieOneClient
from codaf.protocols import InMemoryWebAuthnStore

BASE_URL = "http://localhost:8000"


async def test_v4_migration_upgrades_pre_existing_v1_to_v3_database(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """A live database already at schema_migrations {1,2,3} must gain V4 columns on upgrade."""
    await run_migrations(db_conn)

    # Simulate a live pre-PR-#93 Lakebase database that already recorded versions 1..3
    # before genie_conversation_id / mode / prompt were added to SCHEMA_SQL.
    await db_conn.execute(
        "ALTER TABLE codaf.conversations DROP COLUMN IF EXISTS genie_conversation_id"
    )
    await db_conn.execute("ALTER TABLE codaf.a2ui_surfaces DROP COLUMN IF EXISTS mode")
    await db_conn.execute("ALTER TABLE codaf.a2ui_surfaces DROP COLUMN IF EXISTS prompt")
    await db_conn.execute("DELETE FROM codaf.schema_migrations WHERE version >= 4")

    # Running migrations again MUST apply version 4 and restore all three columns.
    await run_migrations(db_conn)

    cur = await db_conn.execute(
        """
        SELECT table_name, column_name
        FROM information_schema.columns
        WHERE table_schema = 'codaf'
          AND (
            (table_name = 'conversations' AND column_name = 'genie_conversation_id')
            OR (table_name = 'a2ui_surfaces' AND column_name IN ('mode', 'prompt'))
          )
        ORDER BY table_name, column_name
        """
    )
    cols = [(str(r[0]), str(r[1])) for r in await cur.fetchall()]
    assert cols == [
        ("a2ui_surfaces", "mode"),
        ("a2ui_surfaces", "prompt"),
        ("conversations", "genie_conversation_id"),
    ]

    ver_cur = await db_conn.execute(
        "SELECT version FROM codaf.schema_migrations WHERE version = 4"
    )
    assert await ver_cur.fetchone() == (4,)


async def test_ask_genie_and_history_succeed_after_v4_upgrade(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """End-to-end Ask Genie turn + conversation detail must succeed after upgrading from v1..v3."""
    await run_migrations(db_conn)
    await db_conn.execute(
        "ALTER TABLE codaf.conversations DROP COLUMN IF EXISTS genie_conversation_id"
    )
    await db_conn.execute("ALTER TABLE codaf.a2ui_surfaces DROP COLUMN IF EXISTS mode")
    await db_conn.execute("ALTER TABLE codaf.a2ui_surfaces DROP COLUMN IF EXISTS prompt")
    await db_conn.execute("DELETE FROM codaf.schema_migrations WHERE version >= 4")
    await run_migrations(db_conn)

    def _genie_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        name = (body.get("params") or {}).get("name")
        if name == "genie_ask":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "conversation_id": "genie_conv_99",
                            "response_id": "resp_1",
                            "status": "COMPLETED",
                            "final_answer": (
                                "You have 2 meetings today: 10am Standup and 2pm Review."
                            ),
                        }
                    },
                },
            )
        return httpx.Response(404, json={"error": "unexpected tool"})

    genie = GenieOneClient(
        conn=db_conn,
        workspace_host="https://fevm-serverless-9cefok.cloud.databricks.com",
        transport=httpx.MockTransport(_genie_handler),
    )
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner@databricks.com"})
    app = create_main_app(settings=settings, webauthn_store=InMemoryWebAuthnStore())
    app.state.db_conn = db_conn
    app.state.a2ui_engine = A2UIEngine(workspace_host=settings.app_host, db=db_conn)
    app.state.genie_client = genie

    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client:
        me = await client.get("/api/me", headers={"X-Forwarded-User": "owner@databricks.com"})
        csrf = me.json()["csrf_token"]
        resp = await client.post(
            "/api/a2ui/turn",
            headers={
                "X-Forwarded-User": "owner@databricks.com",
                "Origin": BASE_URL,
                "X-CoDAF-CSRF": csrf,
                "X-Forwarded-Access-Token": "obo-test-token",
            },
            json={
                "mode": "ask_genie",
                "prompt": "What's on my calendar today",
                "async_mode": True,
            },
        )
        assert resp.status_code == 202
        data = resp.json()
        conv_id = data["conversation_id"]
        stream_url = data["stream_url"]

        # Wait briefly for background task and stream SSE
        sse = await client.get(
            stream_url,
            headers={"X-Forwarded-User": "owner@databricks.com"},
        )
        assert sse.status_code == 200
        assert "Upstream Gateway Error" not in sse.text
        assert "10am Standup" in sse.text

        # Wait for tracked background tasks to drain
        tasks = list(getattr(app.state, "a2ui_turn_tasks", ()))
        if tasks:
            await asyncio.gather(*tasks)

        detail = await client.get(
            f"/api/a2ui/conversations/{conv_id}",
            headers={"X-Forwarded-User": "owner@databricks.com"},
        )
        assert detail.status_code == 200
        payload = detail.json()
        assert payload["genie_conversation_id"] == "genie_conv_99"
        assert len(payload["turns"]) == 1
        assert payload["turns"][0]["mode"] == "ask_genie"
        assert payload["turns"][0]["prompt"] == "What's on my calendar today"


def test_every_schema_sql_alter_column_has_post_v1_versioned_migration() -> None:
    """Invariant: every ALTER TABLE in V1 SCHEMA_SQL must also exist in a V2+ migration."""
    v1_alters = {
        stmt.strip()
        for stmt in SCHEMA_SQL
        if stmt.strip().upper().startswith("ALTER TABLE ")
    }
    later_stmts = {
        stmt.strip()
        for ver, _name, stmts in VERSIONED_MIGRATIONS
        if ver >= 2
        for stmt in stmts
    }
    missing = sorted(v1_alters - later_stmts)
    assert missing == [], (
        f"ALTER TABLE statements in SCHEMA_SQL (V1) are skipped on existing databases "
        f"unless also present in a V2+ versioned migration: {missing}"
    )
