"""TDD (#181): /api/runs shows each run's evidence pack, and the pack downloads."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

import psycopg

from codaf.evidence import HeadTree, build_evidence_pack
from codaf.skills.partner import Track
from test_evidence_pack_181 import GOOD_CONNECTOR
from test_runs_api_triage import _get, _insert_run

PR = "https://github.com/acme/connector/pull/7"


def _pack_data(tmp_path: Path) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    root = tmp_path / "tree"
    root.mkdir()
    for rel, text in GOOD_CONNECTOR.items():
        (root / rel).write_text(text)
    tree = HeadTree("a" * 40, root, len(GOOD_CONNECTOR), 1, (), 0, False)
    pack = build_evidence_pack(
        track=Track.CONNECTED_ISV, tree=tree, run_id="r_ev", repo="acme/connector",
        base_sha="b" * 40, pr_url=PR, tps_ticket="TPS-9",
    )
    data = {**pack.event_data(), "stored_in": "/Workspace/Users/o/.partyfact/runs/r_ev/evidence"}
    return data, [(f.name, f.data) for f in pack.files]


async def _event(db: psycopg.AsyncConnection, data: dict[str, Any], source: str = "worker") -> None:
    """Both rows the worker writes: the summary and, pointing at it, the contents."""
    summary = {k: v for k, v in data.items() if k != "contents"}
    cur = await db.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
        VALUES ('t1', 'owner-42', 'f1', 'r_ev', %s, 'evidence_pack', %s::jsonb)
        RETURNING event_id
        """,
        (source, json.dumps(summary)),
    )
    row = await cur.fetchone()
    assert row is not None
    await db.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
        VALUES ('t1', 'owner-42', 'f1', 'r_ev', %s, 'evidence_files', %s::jsonb)
        """,
        (source, json.dumps({"pack_event_id": str(row[0]), "contents": data["contents"]})),
    )


async def test_run_results_carry_the_evidence_summary_and_links_not_the_contents(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _insert_run(db_conn, "r_ev", state="in_review", summary="Opened PR #7", pr_url=PR)
    data, files = _pack_data(tmp_path)
    await _event(db_conn, data)
    body = (await _get(db_conn, "/api/runs")).json()
    [run] = body["runs"]
    ev = run["results"]["evidence"]
    assert "contents" not in json.dumps(body)
    assert ev["status"] == "built" and ev["reason"] is None
    assert ev["title"] == "Connected ISV evidence pack (PIRR)" and ev["programme"] == "PIRR"
    assert ev["pwaf"] == {"overall": "PASS", "summary": {"PASS": 13, "FAIL": 0, "WARN": 0,
                                                         "SKIP": 0}}
    assert ev["url_scan"] == {"found": False, "hits_total": 0}  # #187
    assert ev["user_agent"] == {"found": True, "hits_total": 1}
    assert ev["build_report"] == "found" and ev["pr_url"] == PR
    assert [f["name"] for f in ev["files"]] == [name for name, _ in files]
    assert ev["files"][1]["url"] == "/api/runs/r_ev/evidence/1"
    assert ev["zip_url"] == "/api/runs/r_ev/evidence.zip"
    assert ev["stored_in"].endswith("/runs/r_ev/evidence")
    single = (await _get(db_conn, "/api/runs/r_ev")).json()
    assert single["results"]["evidence"] == ev


async def test_runs_without_a_worker_recorded_pack_have_no_evidence(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _insert_run(db_conn, "r_ev", state="in_review", pr_url=PR)
    data, _ = _pack_data(tmp_path)
    await _event(db_conn, data, source="run_folder")  # only the worker writes evidence
    run = (await _get(db_conn, "/api/runs/r_ev")).json()
    assert run["results"]["evidence"] is None
    assert (await _get(db_conn, "/api/runs/r_ev/evidence/0")).status_code == 404


async def test_each_evidence_file_and_the_zip_download_as_attachments(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _insert_run(db_conn, "r_ev", state="in_review", pr_url=PR)
    data, files = _pack_data(tmp_path)
    await _event(db_conn, data)
    resp = await _get(db_conn, "/api/runs/r_ev/evidence/1")
    assert resp.status_code == 200 and resp.content == files[1][1]
    assert resp.headers["content-type"].startswith("application/json")
    assert resp.headers["x-content-type-options"] == "nosniff"
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert f"filename*=UTF-8''{quote(files[1][0])}" in disposition
    resp = await _get(db_conn, "/api/runs/r_ev/evidence.zip")
    assert resp.status_code == 200 and resp.headers["content-disposition"].startswith("attachment")
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        assert {n: zf.read(n) for n in zf.namelist()} == dict(files)
    for bad in ("/api/runs/r_ev/evidence/9", "/api/runs/r_ev/evidence/-1",
                "/api/runs/no/evidence.zip"):
        assert (await _get(db_conn, bad)).status_code == 404


async def test_a_file_whose_stored_hash_does_not_match_is_not_served(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _insert_run(db_conn, "r_ev", state="in_review", pr_url=PR)
    data, _ = _pack_data(tmp_path)
    data["contents"][0] = "dGFtcGVyZWQ="  # base64("tampered")
    await _event(db_conn, data)
    assert (await _get(db_conn, "/api/runs/r_ev/evidence/0")).status_code == 404
    assert (await _get(db_conn, "/api/runs/r_ev/evidence.zip")).status_code == 404


async def test_load_evidence_summary_reads_only_this_runs_worker_pack(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    from codaf.evidence import load_evidence_summary

    await _insert_run(db_conn, "r_ev", state="in_review", pr_url=PR)
    assert await load_evidence_summary(db_conn, "r_ev") is None
    data, files = _pack_data(tmp_path)
    await _event(db_conn, data)
    summary = await load_evidence_summary(db_conn, "r_ev")
    assert summary is not None and [f["name"] for f in summary["files"]] == [n for n, _ in files]
    assert "contents" not in summary
    assert await load_evidence_summary(db_conn, "other") is None


async def test_the_event_tail_never_carries_the_pack_contents(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _insert_run(db_conn, "r_ev", state="in_review", pr_url=PR)
    data, _ = _pack_data(tmp_path)
    await _event(db_conn, data)
    body = (await _get(db_conn, "/api/runs/r_ev/stream")).text
    assert "evidence_pack" in body
    assert "evidence_files" not in body and data["contents"][0] not in body


async def test_a_failed_build_shows_its_reason_and_has_nothing_to_download(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _insert_run(db_conn, "r_ev", state="in_review", pr_url=PR)
    await db_conn.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
        VALUES ('t1', 'owner-42', 'f1', 'r_ev', 'worker', 'evidence_pack', %s::jsonb)
        """,
        (json.dumps({"status": "failed", "reason": "evidence build timed out after 120 s",
                     "title": "MCPM evidence pack", "files": [{"name": "x", "kind": "overview",
                                                                "sha256": "0" * 64}]}),),
    )
    ev = (await _get(db_conn, "/api/runs/r_ev")).json()["results"]["evidence"]
    assert ev["status"] == "failed" and ev["reason"] == "evidence build timed out after 120 s"
    assert ev["files"] == [] and ev["zip_url"] is None
    assert (await _get(db_conn, "/api/runs/r_ev/evidence.zip")).status_code == 404


async def test_a_malformed_listing_shows_and_serves_nothing(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _insert_run(db_conn, "r_ev", state="in_review", pr_url=PR)
    data, _ = _pack_data(tmp_path)
    data["files"].insert(0, {"name": "../../etc/passwd", "kind": "overview", "size": 1})
    data["contents"].insert(0, "")
    await _event(db_conn, data)
    ev = (await _get(db_conn, "/api/runs/r_ev")).json()["results"]["evidence"]
    assert ev["status"] == "failed" and ev["files"] == [] and ev["zip_url"] is None
    assert ev["reason"] == "the evidence pack failed its check"
    assert (await _get(db_conn, "/api/runs/r_ev/evidence/1")).status_code == 404
