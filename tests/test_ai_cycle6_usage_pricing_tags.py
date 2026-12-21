"""TDD tests for Issue #70: per-iteration usage, codaf.llm_calls, Gateway tags & spend rollup."""

from __future__ import annotations

import json

import psycopg

from codaf.db.migrations import run_migrations
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.llm.pricing import (
    build_gateway_request_tags,
    compute_usd_cost,
    query_daily_llm_spend,
    record_llm_call,
)


def test_pricing_table_and_gateway_request_tags() -> None:
    cost = compute_usd_cost(
        model="claude-opus-5-5",
        input_tokens=100_000,
        output_tokens=10_000,
        cache_read_tokens=50_000,
        cache_write_tokens=20_000,
    )
    assert cost > 0.0
    sonnet_cost = compute_usd_cost(
        model="claude-sonnet-5-5",
        input_tokens=100_000,
        output_tokens=10_000,
    )
    assert sonnet_cost > 0.0 and sonnet_cost < cost

    tags_raw = build_gateway_request_tags(factory_id="f1", mode="plan_coding", run_id="r-9")
    tags = json.loads(tags_raw)
    assert tags["factory_id"] == "f1"
    assert tags["mode"] == "plan_coding"
    assert tags["run_id"] == "r-9"


async def test_recorded_llm_calls_roll_up_into_the_run_and_the_daily_spend(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f-spend",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="Spend Factory",
        config=FactoryConfig(intent="Track spend", repo="org/repo"),
    )
    await RunEventRepo(db_conn).create_run(
        run_id="run-spend-1",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f-spend",
        issue_number=1,
        target="sandbox",
        base_sha="abc",
    )

    for iteration in (1, 2):
        await record_llm_call(
            db_conn,
            team_id="t1",
            launched_by="owner-42",
            factory_id="f-spend",
            run_id="run-spend-1",
            conversation_id=None,
            mode="ask_genie",
            model="claude-opus-5-5",
            iteration=iteration,
            request_id=f"req_iter_{iteration}",
            latency_ms=10,
            input_tokens=1000,
            output_tokens=200,
            cache_read_tokens=0,
            cache_write_tokens=0,
            tool_calls=2 - iteration,
            stop_reason="end_turn",
        )
    cur = await db_conn.execute(
        "SELECT iteration, request_id, tool_calls FROM codaf.llm_calls"
        " WHERE factory_id = 'f-spend' ORDER BY iteration ASC"
    )
    assert await cur.fetchall() == [(1, "req_iter_1", 1), (2, "req_iter_2", 0)]

    # Rolled up into codaf.runs.usd_spent AND query_daily_llm_spend()
    r_cur = await db_conn.execute(
        "SELECT usd_spent FROM codaf.runs WHERE run_id = 'run-spend-1'"
    )
    r_row = await r_cur.fetchone()
    assert r_row is not None and float(r_row[0]) > 0.0

    fac_spend, ind_spend = await query_daily_llm_spend(db_conn, factory_id="f-spend")
    assert fac_spend > 0.0 and ind_spend >= fac_spend
