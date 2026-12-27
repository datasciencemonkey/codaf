"""TDD tests for Issue #60: live durable SSE tail, heartbeats, U+2028 safety & 202 async A2UI."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import psycopg

from codaf.a2ui.engine import A2UIEngine
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.migrations import run_migrations
from codaf.db.repos import RunEventRepo
from codaf.execution.artifacts import safe_iter_event_lines
from codaf.interfaces.main_agent import MainAgentEvent, MainAgentEventKind, MainAgentTurn
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"


def test_safe_iter_event_lines_preserves_u2028_inside_json_without_splitting(
    tmp_path: Path,
) -> None:
    # Regression for U+2028 / U+2029 inside JSON (str.splitlines() used to corrupt SSE framing!)
    payload = {"type": "assistant", "text": "line1 line2 line3"}
    (tmp_path / "events.jsonl").write_text(
        json.dumps(payload, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    items = list(safe_iter_event_lines(tmp_path, start_after=0))
    assert len(items) == 1
    seq, safe_json = items[0]
    assert seq == 1
    assert " " not in safe_json and " " not in safe_json
    assert json.loads(safe_json)["text"] == "line1 line2 line3"


async def test_runs_sse_tails_codaf_events_live_emits_keepalives_and_end_on_terminal(
    pg_dsn: str,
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
                run_id="run-sse-live",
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
                run_id="run-sse-live",
                source="worker",
                event_type="step_started",
                data={"msg": "a b"},
            )

        settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                                  "CODAF_OWNER_USER": "owner-42"})
        app = create_main_app(
            settings=settings,
            broker=FakeCredentialBroker(),
        )
        app.state.db_pool = pool
        app.state.sse_poll_interval = 0.03
        app.state.sse_heartbeat_interval = 0.08

        async def _produce_live_events() -> None:
            await asyncio.sleep(0.15)
            async with pool.connection() as c2:
                await RunEventRepo(c2).append_event(
                    team_id="t1",
                    launched_by="owner-42",
                    factory_id="f1",
                    run_id="run-sse-live",
                    source="worker",
                    event_type="step_finished",
                    data={"ok": True},
                )
                await c2.execute(
                    "UPDATE codaf.runs SET state = 'done' WHERE run_id = 'run-sse-live'"
                )

        producer = asyncio.create_task(_produce_live_events())
        chunks: list[str] = []
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
            base_url=BASE_URL,
            timeout=5.0,
        ) as client:
            async with client.stream(
                "GET",
                "/api/runs/run-sse-live/stream",
                headers={"X-Forwarded-User": "owner-42", "Last-Event-ID": str(ev1)},
            ) as resp:
                assert resp.status_code == 200
                assert resp.headers["cache-control"] == "no-cache"
                assert resp.headers["x-accel-buffering"] == "no"
                async for text in resp.aiter_text():
                    chunks.append(text)
        await producer

        full = "".join(chunks)
        assert full.count(": keepalive") >= 2, f"Expected periodic keepalives, got:\n{full}"
        assert "step_finished" in full
        assert "step_started" not in full  # skipped because Last-Event-ID == ev1
        assert "event: end" in full


async def test_runs_sse_replays_the_run_folder_events_with_file_ids_and_sse_headers(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    run_folder = tmp_path / "runs" / "run-ask-1"
    run_folder.mkdir(parents=True)
    (run_folder / "events.jsonl").write_text(
        json.dumps({"type": "assistant", "text": "need input"}) + "\n", encoding="utf-8"
    )
    await RunEventRepo(db_conn).create_run(
        run_id="run-ask-1",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f1",
        issue_number=2,
        target="sandbox",
        base_sha="abc",
    )
    await db_conn.execute(
        "UPDATE codaf.runs SET state = 'awaiting_input', run_folder = %s "
        "WHERE run_id = 'run-ask-1'",
        (str(run_folder),),
    )
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_conn = db_conn
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        sse = await client.get(
            "/api/runs/run-ask-1/stream", headers={"X-Forwarded-User": "owner-42"}
        )
    assert sse.status_code == 200
    assert sse.headers["cache-control"] == "no-cache"
    assert sse.headers["x-accel-buffering"] == "no"
    assert "id: f:1\nevent: run_event" in sse.text and "need input" in sse.text


async def test_a2ui_turn_returns_202_and_streams_live_envelopes_with_bounded_surface_cache(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    engine = A2UIEngine(workspace_host="localhost", db=db_conn, max_cached_surfaces=3)

    # Verify bounded LRU surface cache evicts oldest while Postgres fallback still loads it
    sids: list[str] = []
    for i in range(5):
        env = engine.create_turn_surface(mode="ask_genie", prompt=f"q{i}", answer_text=f"a{i}")
        await engine.persist_envelope(env, team_id="t1", launched_by="owner-42", factory_id="f1")
        sids.append(env["surface_id"])
    assert len(engine._surfaces) <= 3
    # Oldest evicted surface is still durably loaded from Postgres
    recovered = await engine.get_surface_async(sids[0])
    assert recovered is not None and recovered.current_seq == 1

    # Verify POST /api/a2ui/turn with a (slow) main agent returns 202 {surface_id, stream_url}
    class _FakeSlowMainAgent:
        async def stream_turn(self, turn: MainAgentTurn) -> AsyncIterator[MainAgentEvent]:
            await asyncio.sleep(0.12)
            env = engine.create_turn_surface(
                mode=turn.mode, prompt=turn.prompt, answer_text=f"Live answer for: {turn.prompt}"
            )
            yield MainAgentEvent(
                MainAgentEventKind.SURFACE, {"envelope": env, "final": True, "ephemeral": False}
            )
            yield MainAgentEvent(MainAgentEventKind.DONE, {"outcome": "ok"})

    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.a2ui_engine = engine
    app.state.main_agent = _FakeSlowMainAgent()
    app.state.sse_heartbeat_interval = 0.05

    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    hdrs = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
        timeout=5.0,
    ) as client:
        r_202 = await client.post(
            "/api/a2ui/turn",
            json={"mode": "ask_genie", "prompt": "Stream this live", "factory_id": "f1"},
            headers=hdrs,
        )
        assert r_202.status_code == 202
        body = r_202.json()
        assert body["surface_id"]
        assert body["stream_url"] == f"/api/a2ui/stream/{body['surface_id']}"

        # Subscribe to stream_url and receive the live envelope + event: end
        sse_chunks: list[str] = []
        async with client.stream("GET", body["stream_url"], headers=hdrs) as sresp:
            assert sresp.status_code == 200
            async for chunk in sresp.aiter_text():
                sse_chunks.append(chunk)
        full_sse = "".join(sse_chunks)
        assert "event: a2ui" in full_sse
        assert "Live answer for: Stream this live" in full_sse
        assert "event: end" in full_sse
