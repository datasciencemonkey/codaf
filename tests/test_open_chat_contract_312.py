"""The open-chat contract (#312), through the real app and real Postgres.

A run without a chat says so (``chat.state`` ``none``) and both chat routes refuse it; the
open chat's own routes are in ``test_open_chat_routes_313.py``. The status chart's numbers are
composed from the runs as the Floor groups them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from test_floorplan_views_198 import _app, _factory, _get, _json, _post, _run


async def _ended(db: psycopg.AsyncConnection, run_id: str, at: datetime) -> None:
    await db.execute("UPDATE codaf.runs SET ended_at = %s WHERE run_id = %s", (at, run_id))


@pytest.mark.parametrize(
    ("route", "body"),
    [("close", {}), ("messages", {"text": "Add a retry to the Genie client too"})],
)
async def test_chat_routes_refuse_a_run_without_a_chat(
    db_conn: psycopg.AsyncConnection, route: str, body: dict[str, object]
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="in_review", pr_url="https://github.com/acme/conn/pull/4")
    app = _app(db_conn)

    view = await _json(app, "/api/floor/runs/run-a")
    assert (view["chat"]["state"], view["chat"]["can_close"], view["updates"]) == (
        "none", False, [])
    refused = await _post(app, f"/api/runs/run-a/{route}", body)
    assert refused.status_code == 409, refused.text
    assert (await _post(app, f"/api/runs/run-gone/{route}", body)).status_code == 404


async def test_floor_stats_count_the_floor_now_and_done_per_day(
    db_conn: psycopg.AsyncConnection,
) -> None:
    offset = -300  # the owner's clock, five hours behind UTC
    local = datetime.now(UTC) + timedelta(minutes=offset)
    noon = datetime(local.year, local.month, local.day, 12, tzinfo=UTC) - timedelta(minutes=offset)
    await _factory(db_conn, "f1", "acme/conn")
    await _factory(db_conn, "f2", "acme/mcp")
    await _run(db_conn, "working", factory_id="f1", issue_number=1)
    await _run(db_conn, "stopped", factory_id="f1", issue_number=2, state="failed")
    for run_id, factory_id, issue, days_ago in (
        ("today", "f1", 3, 0), ("archived-today", "f1", 4, 0), ("two-days", "f1", 5, 2),
        ("too-old", "f1", 6, 7), ("yesterday", "f2", 1, 1),
    ):
        await _run(db_conn, run_id, factory_id=factory_id, issue_number=issue, state="in_review",
                   pr_url=f"https://github.com/acme/x/pull/{issue}")
        await _ended(db_conn, run_id, noon - timedelta(days=days_ago))
    # Archiving a run takes it off the Floor, not out of the days it was done
    await db_conn.execute("UPDATE codaf.runs SET archived_at = NOW() WHERE run_id LIKE 'archived%'")
    # A run that ended without a PR is not done
    await _run(db_conn, "no-pr", factory_id="f2", issue_number=2, state="needs_human")
    await _ended(db_conn, "no-pr", noon)

    stats = await _json(_app(db_conn), f"/api/floor/stats?utc_offset_minutes={offset}")

    days = [(local.date() - timedelta(days=n)).isoformat() for n in range(6, -1, -1)]
    assert stats["utc_offset_minutes"] == offset
    assert (stats["in_work"], stats["needs_you"], stats["done_today"]) == (1, 2, 2)
    assert stats["done_per_day"] == [
        {"day": d, "done": n} for d, n in zip(days, [0, 0, 0, 0, 1, 1, 2], strict=True)
    ]
    repos = {r["repo"]: r for r in stats["repos"]}
    assert sorted(repos) == ["acme/conn", "acme/mcp"]
    conn, mcp = repos["acme/conn"], repos["acme/mcp"]
    assert (conn["in_work"], conn["needs_you"], conn["done_today"]) == (1, 1, 2)
    assert [d["done"] for d in conn["done_per_day"]] == [0, 0, 0, 0, 1, 0, 2]
    assert (mcp["in_work"], mcp["needs_you"], mcp["done_today"]) == (0, 1, 0)
    assert [d["done"] for d in mcp["done_per_day"]] == [0, 0, 0, 0, 0, 1, 0]
    assert (await _get(_app(db_conn), "/api/floor/stats?utc_offset_minutes=901")).status_code == 422
