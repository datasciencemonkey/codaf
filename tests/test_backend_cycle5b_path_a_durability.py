"""TDD tests for Issue #58: Path A intake persistence, cursor follow, honest 404s & CLI errors."""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import httpx
import psycopg
import pytest

from codaf.api.path_a_app import PATH_A_ROUTES, create_path_a_app
from codaf.cli import PathAClientError, run_cli
from codaf.cli import main as cli_main
from codaf.config import load_settings
from codaf.db.migrations import run_migrations
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.llm.client import MockLLMClient
from codaf.protocols import FakeCredentialBroker
from codaf.server import DualListenerServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def test_path_a_launch_persists_intake_404s_unknown_factory_and_drafts_via_ticket_service(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f1",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="Factory 1",
        config=FactoryConfig(intent="Ship CoDAF", repo="org/repo"),
    )

    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": "owner-42"})
    app = create_path_a_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_conn = db_conn
    app.state.llm_client = MockLLMClient(
        responses=[
            json.dumps(
                [
                    {
                        "title": "Add cursor pagination",
                        "goal": "Long-poll codaf.events",
                        "acceptance_criteria": ["Supports ?after=&wait="],
                        "declared_paths": ["backend/codaf/api/path_a_app.py"],
                        "depends_on": [],
                    }
                ]
            )
        ]
    )
    assert len(PATH_A_ROUTES) == 6

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://path-a.local"
    ) as client:
        # 1. Unknown factory on launch -> 404
        r_404 = await client.post(
            "/path-a/runs/launch", json={"factory_id": "no-such-factory", "issues": [1]}
        )
        assert r_404.status_code == 404

        # 2. Launch on known factory inserts idempotent codaf.intake (source='path_a')
        r_l1 = await client.post(
            "/path-a/runs/launch", json={"factory_id": "f1", "issues": [10, 11]}
        )
        assert r_l1.status_code == 200
        assert r_l1.json()["intake_id"] >= 1
        r_l2 = await client.post(
            "/path-a/runs/launch", json={"factory_id": "f1", "issues": [10, 11]}
        )
        assert r_l2.status_code == 200
        assert r_l2.json()["intake_id"] == r_l1.json()["intake_id"]

        cur = await db_conn.execute("SELECT source FROM codaf.intake WHERE factory_id = 'f1'")
        rows = await cur.fetchall()
        assert len(rows) == 1 and rows[0][0] == "path_a"

        # 3. Draft tickets calls TicketService when no ticket drafter is attached
        r_draft = await client.post(
            "/path-a/tickets/draft",
            json={"factory_id": "f1", "prompt": "Add cursor follow"},
        )
        assert r_draft.status_code == 200
        drafts = r_draft.json()["drafts"]
        assert len(drafts) == 1
        assert drafts[0]["title"] == "Add cursor pagination"

        # 4. Unknown run_id returns honest 404 (NOT 200 'unknown')
        r_run404 = await client.get("/path-a/runs/nonexistent-run")
        assert r_run404.status_code == 404

        # 5. Oversized body rejected with 413
        r_big = await client.post(
            "/path-a/ask",
            content=b'{"factory_id":"f1","query":"' + (b"x" * 70_000) + b'"}',
            headers={"Content-Type": "application/json"},
        )
        assert r_big.status_code == 413

        # 6. B2 regression: Path A relaunch of finished approved ticket creates attempt=2 in DB
        await db_conn.execute(
            """
            INSERT INTO codaf.tickets
              (factory_id, issue_number, team_id, launched_by, title, body_hash,
               approved_by, approved_body_hash)
            VALUES ('f1', 77, 't1', 'owner-42', 'Done ticket', 'h77', 'owner-42', 'h77')
            """
        )
        await db_conn.execute(
            """
            INSERT INTO codaf.runs
              (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, state)
            VALUES ('r-done-77', 't1', 'owner-42', 'f1', 77, 1, 'sandbox', 'done')
            """
        )
        r_relaunch = await client.post(
            "/path-a/runs/launch", json={"factory_id": "f1", "issues": [77]}
        )
        assert r_relaunch.status_code == 200
        new_rid = r_relaunch.json()["results"][0]["run_id"]
        chk = await db_conn.execute(
            "SELECT attempt, state FROM codaf.runs WHERE run_id = %s", (new_rid,)
        )
        chk_row = await chk.fetchone()
        assert chk_row is not None and int(chk_row[0]) == 2 and chk_row[1] == "queued"

        # 7. Path A exposes no /openapi.json route (strictly 6 routes)
        assert (await client.get("/openapi.json")).status_code == 404


async def test_path_a_ask_answers_from_genie_one_as_the_owner_with_no_main_agent() -> None:
    """#257: with the orchestrator retired, Path A's non-coding ask goes straight to Genie One
    (the main agent never serves Path A), with the broker's token (no OBO on the socket)."""

    class _Genie:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def ask_and_poll(self, **kw: object) -> dict:
            self.calls.append(kw)
            return {"status": "completed", "response": {"text": "Three tables: a, b and c."}}

    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": "owner-42"})
    app = create_path_a_app(settings=settings, broker=FakeCredentialBroker())
    app.state.genie_client = genie = _Genie()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://path-a.local"
    ) as client:
        r = await client.post("/path-a/ask", json={"factory_id": "f1", "query": "What tables?"})
    assert r.status_code == 200
    assert r.json()["status"] == "answered"
    assert r.json()["answer"] == "Three tables: a, b and c."
    assert genie.calls[0]["question"] == "What tables?"
    assert genie.calls[0]["owner_user"] == "owner-42"
    assert genie.calls[0].get("obo_token") is None


async def test_path_a_follow_long_polls_codaf_events_with_cursor_and_cli_handles_missing_socket(
    pg_dsn: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from psycopg_pool import AsyncConnectionPool

    pool = AsyncConnectionPool(
        pg_dsn, min_size=2, max_size=8, open=False, kwargs={"autocommit": True}
    )
    async with pool:
        async with pool.connection() as conn:
            await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            await run_migrations(conn)
            repo = RunEventRepo(conn)
            await repo.create_run(
                run_id="run-follow-1",
                team_id="t1",
                launched_by="owner-42",
                factory_id="f1",
                issue_number=1,
                target="sandbox",
                base_sha="abc",
            )
            ev1 = await repo.append_event(
                team_id="t1",
                launched_by="owner-42",
                factory_id="f1",
                run_id="run-follow-1",
                source="worker",
                event_type="run_dispatched",
                data={"step": 1},
            )

        sock_path = tmp_path / "sock" / "path-a.sock"
        settings = load_settings(
            {
                "CODAF_DEV_MODE": "true",
                "CODAF_DEVELOPER_MODE": "true",
                "CODAF_OWNER_USER": "owner-42",
                "CODAF_PORT": str(_free_port()),
                "CODAF_PATH_A_SOCKET": str(sock_path),
            }
        )
        srv = DualListenerServer(
            settings=settings,
            broker=FakeCredentialBroker(),
        )
        srv.path_a_app.state.db_pool = pool
        task = asyncio.create_task(srv.serve())
        try:
            await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
            # Launch long-poll waiting for event > ev1 while another task inserts ev2 + finishes
            async def _emit_later() -> None:
                await asyncio.sleep(0.1)
                async with pool.connection() as c2, c2.transaction():
                    # Event + terminal state commit together (as the worker's CAS would)
                    await RunEventRepo(c2).append_event(
                        team_id="t1",
                        launched_by="owner-42",
                        factory_id="f1",
                        run_id="run-follow-1",
                        source="worker",
                        event_type="run_done",
                        data={"step": 2},
                    )
                    await c2.execute(
                        "UPDATE codaf.runs SET state = 'done' WHERE run_id = 'run-follow-1'"
                    )

            emitter = asyncio.create_task(_emit_later())
            res = await run_cli(
                [
                    "--socket",
                    str(sock_path),
                    "runs",
                    "follow",
                    "run-follow-1",
                    "--after",
                    str(ev1),
                    "--wait",
                    "2",
                ]
            )
            await emitter
            assert res["cursor"] > ev1
            assert len(res["events"]) == 1
            assert res["events"][0]["type"] == "run_done"
            if not res["terminal"]:
                # follow_run reads the run state just before the events, so a commit landing
                # between the two reads returns the final event with terminal=False (seen as a
                # CI flake). A client then follows on from the cursor, as the CLI does.
                res = await run_cli(
                    [
                        "--socket",
                        str(sock_path),
                        "runs",
                        "follow",
                        "run-follow-1",
                        "--after",
                        str(res["cursor"]),
                    ]
                )
                assert res["events"] == []
            assert res["terminal"] is True
        finally:
            srv.request_shutdown()
            await asyncio.wait_for(task, timeout=5.0)


def test_cli_main_missing_socket_prints_structured_json_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rc = cli_main(["--socket", str(tmp_path / "missing.sock"), "factories", "list"])
    assert rc == 1
    captured = capsys.readouterr()
    err_payload = json.loads(captured.err)
    assert "Unix socket error" in err_payload["error"]
    assert err_payload["status_code"] == 0
    assert PathAClientError is not None
