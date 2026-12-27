"""TDD (#346): a message or run proposal says whether it came through PartyFact's ``/mcp``.

The MCP tools themselves (``start_run``, ``message_worker`` marked ``mcp`` with the client's
name, and the ``mcp_call`` audit line) are pinned in ``test_mcp_server_344.py``; an app-sent
message in ``test_message_worker_314.py``. Here: the client name's cleaning, the proposal's
decision events, and rows recorded before #346.
"""

from __future__ import annotations

import psycopg
import pytest

from codaf.api import mcp
from codaf.api.floor_stream import _chat_frame
from codaf.api.runs import TailRow
from codaf.developer.agent.tools import dispatch_run
from test_floorplan_views_198 import OWNER, _app, _factory, _json, _post, _run
from test_message_worker_314 import SESSION_A
from test_one_input_221 import _Lookup


def _named(name: object) -> dict[str, object]:
    return {"_meta": {"io.modelcontextprotocol/clientInfo": {"name": name, "version": "1"}}}


def test_the_mcp_client_name_is_one_clipped_line_of_plain_text() -> None:
    assert mcp.client_name(_named("Claude Code")) == "Claude Code"
    # Self-reported and untrusted: no control or format characters, no line breaks, 64 at most
    assert mcp.client_name(_named("Claude‮\n\tCode\x1b[31m  ok")) == "Claude Code [31m ok"
    assert mcp.client_name(_named("x" * 500)) == "x" * mcp.MCP_CLIENT_CHARS
    for nothing in ({}, {"_meta": []}, _named(None), _named(7), _named(" ​\n")):
        assert mcp.client_name(nothing) is None


async def test_a_proposals_decision_events_say_where_it_came_from(
    db_conn: psycopg.AsyncConnection,
) -> None:
    by_mcp = await dispatch_run(db_conn, owner_user=OWNER, repo="acme/conn", intent="add a retry",
                                lookup=_Lookup(), via="mcp", mcp_client="Claude Code")
    in_app = await dispatch_run(db_conn, owner_user=OWNER, repo="acme/conn", intent="add a test",
                                lookup=_Lookup(), via="app")
    app = _app(db_conn)
    cards = {a["approval_id"]: a for a in await _json(app, "/api/approvals")}
    mcp_card, app_card = (cards[f"proposal:{r['intake_id']}"] for r in (by_mcp, in_app))
    assert (app_card["proposal"]["via"], app_card["proposal"]["mcp_client"]) == ("app", None)

    [run] = mcp_card["proposal"]["runs"]
    approved = await _post(app, f"/api/proposals/{by_mcp['intake_id']}/approve", {"tickets": [{
        "issue_number": run["issue_number"], "expected_body_hash": run["body_hash"],
        "expected_paths": run["paths"], "expected_depends_on": run["depends_on"]}]})
    assert approved.status_code == 200, approved.text
    dismissed = await _post(app, f"/api/proposals/{in_app['intake_id']}/dismiss")
    assert dismissed.status_code == 200, dismissed.text

    cur = await db_conn.execute(
        "SELECT type, data->>'via', data->>'mcp_client' FROM codaf.events"
        " WHERE type LIKE 'run_proposal_%' ORDER BY event_id")
    assert await cur.fetchall() == [
        ("run_proposal_approved", "mcp", "Claude Code"), ("run_proposal_dismissed", "app", None)]
    decided = {a["approval_id"]: a for a in await _json(app, "/api/approvals")}
    assert decided[mcp_card["approval_id"]]["proposal"]["via"] == "mcp"  # its receipt keeps it


async def test_what_was_recorded_before_346_reads_via_null(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="running")
    legacy = ("message_id, run_id, team_id, launched_by, factory_id, sent_by, text, sandbox_id,"
              " attempt_id, omni_session_id")
    await db_conn.execute(
        f"INSERT INTO codaf.worker_messages ({legacy}) VALUES"  # noqa: S608 - constants
        " (%s, 'run-a', 't1', %s, 'f1', %s, 'hi', 'sbx-1', 'a1', %s)",
        ("a" * 32, OWNER, OWNER, SESSION_A),
    )

    message = (await _json(_app(db_conn), "/api/floor/runs/run-a"))["chat"]["latest_message"]
    assert (message["via"], message["mcp_client"]) == (None, None)
    # A live frame replayed from an event written before #346 still streams as a message
    data = {k: message[k] for k in ("message_id", "run_id", "text", "sent_at", "state", "reason")}
    frame = _chat_frame("run-a", TailRow(1, None, "human", "worker_message", data))
    assert frame is not None and frame[1].via is None
    # The client's name goes only with an MCP-sent row
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute(
            f"INSERT INTO codaf.worker_messages ({legacy}, via, mcp_client) VALUES"  # noqa: S608
            " (%s, 'run-a', 't1', %s, 'f1', %s, 'hi', 'sbx-1', 'a1', %s, 'app', 'Claude Code')",
            ("b" * 32, OWNER, OWNER, SESSION_A),
        )
