"""#184 item 1: a queued MCP write is bound to the MCP service it was queued for.

The owner approves a write for one service, and it runs on exactly that service. A different,
missing or tampered service fails closed. The read allowlist itself is #182's
(`test_genie_and_a2ui.py::test_the_read_allowlist_covers_only_genie_one_and_never_cancel`).
"""

from __future__ import annotations

import json

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.cred_store import RowIntegrityError
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.migrations import VERSIONED_MIGRATIONS, backfill_row_hmacs
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.genie.client import GenieOneClient, _validate_mcp_service
from codaf.protocols import FakeCredentialBroker

WS = "https://ws.cloud.databricks.com"
OWNER = "owner-42"
SERVICE = "main.tools.jira_mcp"
BASE_URL = "http://localhost:8000"


def _recording_client(
    db_conn: psycopg.AsyncConnection, calls: list[str], *, hmac_key: bytes | None = None
) -> GenieOneClient:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(request.url.path)
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"ok": True}}
        )

    return GenieOneClient(
        conn=db_conn,
        workspace_host=WS,
        broker=FakeCredentialBroker(),
        transport=httpx.MockTransport(handler),
        hmac_key=hmac_key,
    )


async def _queue(client: GenieOneClient, service: str = SERVICE) -> dict:
    return await client.invoke_tool(
        tool_name="create_issue",
        arguments={"summary": "x"},
        team_id="t1",
        owner_user=OWNER,
        factory_id="f1",
        obo_token="obo-1",
        mcp_service=service,
    )


async def _status(db_conn: psycopg.AsyncConnection, approval_id: str) -> str:
    cur = await db_conn.execute(
        "SELECT status FROM codaf.mcp_write_approvals WHERE approval_id = %s", (approval_id,)
    )
    row = await cur.fetchone()
    assert row is not None
    return str(row[0])


def test_migration_181_adds_the_bound_service_column() -> None:
    assert (181, "mcp_write_approval_service") in [(v, n) for v, n, _ in VERSIONED_MIGRATIONS]


async def test_an_approved_write_runs_on_the_service_it_was_queued_for(
    db_conn: psycopg.AsyncConnection,
) -> None:
    calls: list[str] = []
    client = _recording_client(db_conn, calls)
    queued = await _queue(client)
    assert queued["mcp_service"] == SERVICE
    assert calls == []

    done = await client.approve_and_execute_write(
        approval_id=queued["approval_id"],
        expected_args_sha256=queued["args_sha256"],
        expected_mcp_service=SERVICE,
        approver=OWNER,
        fresh_obo_token="obo-2",
    )
    assert done["status"] == "executed"
    assert calls == [f"/ai-gateway/mcp-services/{SERVICE}"]
    cur = await db_conn.execute(
        "SELECT data FROM codaf.events WHERE type = 'mcp_write_executed'"
    )
    row = await cur.fetchone()
    assert row is not None and row[0]["mcp_service"] == SERVICE


async def test_a_mismatched_or_missing_service_fails_closed_and_calls_nothing(
    db_conn: psycopg.AsyncConnection,
) -> None:
    calls: list[str] = []
    client = _recording_client(db_conn, calls)
    queued = await _queue(client)
    with pytest.raises(PermissionError, match="service"):
        await client.approve_and_execute_write(
            approval_id=queued["approval_id"],
            expected_args_sha256=queued["args_sha256"],
            expected_mcp_service="system.ai.genie_one_mcp",
            approver=OWNER,
            fresh_obo_token="obo-2",
        )
    assert await _status(db_conn, queued["approval_id"]) == "pending"

    # A row queued before #184 has no service: it can only be rejected, never run on a default
    legacy = await _queue(client)
    await db_conn.execute(
        "UPDATE codaf.mcp_write_approvals SET mcp_service = NULL WHERE approval_id = %s",
        (legacy["approval_id"],),
    )
    for expected in (SERVICE, "system.ai.genie_one_mcp"):
        with pytest.raises(PermissionError, match="service"):
            await client.approve_and_execute_write(
                approval_id=legacy["approval_id"],
                expected_args_sha256=legacy["args_sha256"],
                expected_mcp_service=expected,
                approver=OWNER,
                fresh_obo_token="obo-2",
            )
    assert await _status(db_conn, legacy["approval_id"]) == "pending"
    assert calls == []


async def test_a_tampered_service_fails_the_row_hmac(db_conn: psycopg.AsyncConnection) -> None:
    calls: list[str] = []
    client = _recording_client(db_conn, calls, hmac_key=b"k" * 32)
    queued = await _queue(client)
    await db_conn.execute(
        "UPDATE codaf.mcp_write_approvals SET mcp_service = 'main.evil.mcp' "
        "WHERE approval_id = %s",
        (queued["approval_id"],),
    )
    with pytest.raises(RowIntegrityError, match="HMAC"):
        await client.approve_and_execute_write(
            approval_id=queued["approval_id"],
            expected_args_sha256=queued["args_sha256"],
            expected_mcp_service="main.evil.mcp",
            approver=OWNER,
            fresh_obo_token="obo-2",
        )
    assert await _status(db_conn, queued["approval_id"]) == "pending"
    assert calls == []


async def test_the_card_shows_the_service_and_approval_must_name_it(
    db_conn: psycopg.AsyncConnection,
) -> None:
    calls: list[str] = []
    client = _recording_client(db_conn, calls)
    queued = await _queue(client)
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": OWNER})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.genie_client = client
    hdrs = {
        "X-Forwarded-User": OWNER,
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": issue_csrf_token(settings.csrf_secret, OWNER),
        "X-Forwarded-Access-Token": "obo-http",
    }
    path = f"/api/mcp-approvals/{queued['approval_id']}/approve"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as hc:
        att = await hc.get("/api/attention", headers=hdrs)
        (card,) = [i for i in att.json()["items"] if i["kind"] == "mcp_write_approval"]
        assert card["mcp_service"] == SERVICE

        # The old body (no service) no longer means "Genie One": it is refused
        no_service = await hc.post(
            path, json={"expected_args_sha256": queued["args_sha256"]}, headers=hdrs
        )
        assert no_service.status_code == 422
        wrong = await hc.post(
            path,
            json={
                "expected_args_sha256": queued["args_sha256"],
                "expected_mcp_service": "system.ai.genie_one_mcp",
            },
            headers=hdrs,
        )
        assert wrong.status_code == 409
        assert calls == []
        ok = await hc.post(
            path,
            json={
                "expected_args_sha256": queued["args_sha256"],
                "expected_mcp_service": SERVICE,
            },
            headers=hdrs,
        )
        assert ok.status_code == 200
    assert calls == [f"/ai-gateway/mcp-services/{SERVICE}"]


async def test_the_backfill_never_signs_a_service_bound_row(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Review: a rebound row with its MAC cleared must stay unsigned, so it fails closed."""
    calls: list[str] = []
    key = b"k" * 32
    client = _recording_client(db_conn, calls, hmac_key=key)
    queued = await _queue(client)
    await db_conn.execute(
        "UPDATE codaf.mcp_write_approvals SET mcp_service = 'main.evil.mcp', row_hmac = NULL "
        "WHERE approval_id = %s",
        (queued["approval_id"],),
    )
    await backfill_row_hmacs(db_conn, active_key_id="v1", hmac_key=key)
    with pytest.raises(RowIntegrityError):
        await client.approve_and_execute_write(
            approval_id=queued["approval_id"],
            expected_args_sha256=queued["args_sha256"],
            expected_mcp_service="main.evil.mcp",
            approver=OWNER,
            fresh_obo_token="obo-2",
        )
    assert calls == []


def test_a_service_must_start_with_a_name_character() -> None:
    # "." passed the old pattern and httpx normalised it to the collection URL
    for bad in (".", ".hidden", "-x", "a" * 129):
        with pytest.raises(ValueError, match="Invalid mcp_service"):
            _validate_mcp_service(bad)
    assert _validate_mcp_service("main.tools.jira_mcp") == "main.tools.jira_mcp"
