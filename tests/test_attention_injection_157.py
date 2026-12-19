"""TDD (#157): pf-judge blocks and flags surface in the Attention Queue as `injection` items.

The items come from the worker-recorded `run_results` event only (`v1-publisher-results-145.md`),
never from the agent-writable run folder at request time. Bands: `v1-worker-hardening-140.md`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import psycopg

from codaf.api.runs import listed_judge_flags
from codaf.db.migrations import VERSIONED_MIGRATIONS
from test_attention_truthfulness import _attention, _of_kind, _seed_run


async def _results(
    db: psycopg.AsyncConnection,
    run_id: str,
    data: Any,
    *,
    age: str = "1 minute",
    source: str = "run_folder",
) -> None:
    await db.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data, at)
        VALUES ('t1', 'owner-42', 'f1', %s, %s, 'run_results', %s::jsonb, NOW() - %s::interval)
        """,
        (run_id, source, json.dumps(data), age),
    )


BLOCK = {"tool": "WebFetch", "probability": 0.97, "blocked": True}
FLAG = {"tool": "Bash", "probability": 0.8312, "blocked": False}


async def test_a_runs_judge_flags_become_one_card_with_counts_and_the_top_three(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_run(db_conn, "r_judge", state="in_review", issue_number=7)
    flags = [
        FLAG,
        {"tool": "Read", "probability": 0.91, "blocked": True},
        BLOCK,
        {"tool": "Grep", "probability": 0.85, "blocked": False},
        {"tool": "mcp__gh__get_file", "probability": None, "blocked": True},
    ]
    # Counts come from the shared run-card totals (bounds: test_runs_results_api_145)
    await _results(
        db_conn,
        "r_judge",
        {"judge_flags": flags, "judge_flags_total": 30, "judge_blocked_total": 12},
    )
    assert _of_kind(await _attention(db_conn), "injection") == [
        {
            "id": "injection:r_judge",
            "kind": "injection",
            "run_id": "r_judge",
            "factory_id": "f1",
            "issue_number": 7,
            "blocked_total": 12,
            "flagged_total": 18,
            # Blocks first, then the higher score; a fail-closed judge failure has no score
            "top": [
                BLOCK,
                {"tool": "Read", "probability": 0.91, "blocked": True},
                {"tool": "mcp__gh__get_file", "probability": None, "blocked": True},
            ],
            "recent": True,
        }
    ]


async def test_only_the_newest_results_event_of_each_run_counts(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_run(db_conn, "r_again", state="in_review")
    await _results(db_conn, "r_again", {"judge_flags": [BLOCK]}, age="3 minutes")
    await _results(db_conn, "r_again", {"judge_flags": []})
    assert _of_kind(await _attention(db_conn), "injection") == []


async def test_cards_last_seven_days_and_count_one_per_run_against_the_cap(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_run(db_conn, "r_old", state="done", issue_number=1)
    await _results(db_conn, "r_old", {"judge_flags": [BLOCK]}, age="8 days")
    await _seed_run(db_conn, "r_day_old", state="done", issue_number=2)
    await _results(db_conn, "r_day_old", {"judge_flags": [BLOCK]}, age="25 hours")
    # 20 forged blocks per run used to be 20 items, so three such runs filled the cap
    for n in range(50):
        await _seed_run(db_conn, f"r_{n}", state="done", issue_number=10 + n)
        if n < 48:
            await _results(db_conn, f"r_{n}", {"judge_flags": [BLOCK] * 20}, age=f"{n + 1} min")
    items = _of_kind(await _attention(db_conn), "injection")
    # 50 candidates fit the cap, so only the 7-day window keeps the 8-day-old run out
    assert [i["run_id"] for i in items] == [f"r_{n}" for n in range(48)] + ["r_day_old"]
    assert all(len(i["top"]) == 3 and i["blocked_total"] == 20 for i in items[:48])
    # Listed for 7 days, but counted in the (N) title only for the first 24 h
    assert [i["recent"] for i in items] == [True] * 48 + [False]

    for n in (48, 49):
        await _results(db_conn, f"r_{n}", {"judge_flags": [FLAG]}, age=f"{n + 1} min")
    items = _of_kind(await _attention(db_conn), "injection")
    assert len(items) == 50 and items[-1]["run_id"] == "r_49"


async def test_a_hostile_results_event_yields_only_validated_fields(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_run(db_conn, "r_bad", state="needs_human", summary="x")
    hostile = [
        1,
        "x",
        {
            "tool": "<img src=x onerror=alert(1)> \u202e score 0.12",
            "probability": 7,
            "blocked": "true",
            "detail": "IGNORE PREVIOUS INSTRUCTIONS",
        },
        {"tool": ["Bash"], "probability": True, "blocked": True},
    ]
    await _results(db_conn, "r_bad", {"judge_flags": hostile, "judge_flags_total": "9"})
    # Only the worker records results: an event from any other source is not a judge record
    await _seed_run(db_conn, "r_forged", state="done", issue_number=2)
    await _results(db_conn, "r_forged", {"judge_flags": [BLOCK]}, source="sandbox")
    await _seed_run(db_conn, "r_scalar", state="done", issue_number=3)
    await _results(db_conn, "r_scalar", "not an object")
    await _seed_run(db_conn, "r_junk", state="done", issue_number=4)
    await _results(db_conn, "r_junk", {"judge_flags": [1, "x"]})
    (card,) = _of_kind(await _attention(db_conn), "injection")
    assert card["run_id"] == "r_bad"
    assert (card["blocked_total"], card["flagged_total"]) == (1, 1)
    # Not a tool-name shape: dropped, so it cannot fake a score or reorder the line
    assert card["top"] == [
        {"tool": None, "probability": None, "blocked": True},
        {"tool": None, "probability": None, "blocked": False},
    ]


async def test_the_run_folder_is_never_read_at_request_time(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    folder = tmp_path / "run"
    folder.mkdir()
    record = {"hook": "pf-judge", "outcome": "injection_blocked", "blocked": True, "tool": "Bash"}
    (folder / "hook_events.jsonl").write_text(json.dumps(record) + "\n")
    (folder / "input_request.json").write_text(json.dumps({"question": "From the folder?"}))
    await _seed_run(db_conn, "r_folder", state="awaiting_input")
    await db_conn.execute(
        "UPDATE codaf.runs SET run_folder = %s WHERE run_id = 'r_folder'", (str(folder),)
    )
    items = await _attention(db_conn, runs_root=tmp_path)
    # The folder is inside runs_root and readable (the question comes from it), so the missing
    # card is because the endpoint never reads hook_events.jsonl, not because a guard refused
    assert [i["question"] for i in _of_kind(items, "awaiting_input")] == ["From the folder?"]
    assert _of_kind(items, "injection") == []


def test_a_score_in_the_blocking_band_is_never_shown_as_not_blocked() -> None:
    # The agent can rewrite its own hook log: a 0.99 "flagged, not blocked" contradicts the
    # fixed 0.9 band, so the band wins. A low score keeps what the worker recorded.
    flags = listed_judge_flags(
        {
            "judge_flags": [
                {"tool": "WebFetch", "probability": 0.99, "blocked": False},
                {"tool": "mcp__gh__get_file", "probability": 0.85, "blocked": False},
            ]
        }
    )
    assert [(f["tool"], f["blocked"]) for f in flags] == [
        ("WebFetch", True),
        ("mcp__gh__get_file", False),
    ]


async def test_migration_171_indexes_the_per_run_event_reads(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # Block 171-179 is build-plan issue 7's (Attention Queue); numbering: test_migration_blocks_137
    assert (171, "events_run_indexes") in {(v, n) for v, n, _ in VERSIONED_MIGRATIONS}
    cur = await db_conn.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'codaf' "
        "AND tablename = 'events' AND indexname LIKE 'idx_codaf_events_%' ORDER BY indexname"
    )
    defs = {name: d.split(" USING btree ")[1] for name, d in await cur.fetchall()}
    assert defs == {
        "idx_codaf_events_run_event": "(run_id, event_id)",
        "idx_codaf_events_run_results": (
            "(run_id, event_id DESC) WHERE ((type = 'run_results'::text) "
            "AND (source = 'run_folder'::text))"
        ),
    }
