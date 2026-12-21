"""The committed contract (#198): ``shared/openapi.json`` and ``shared/events.schema.json`` are
exactly what ``scripts/export_openapi.py`` builds from the code, and they carry every
Floorplan view."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.export_openapi import render_contract

from codaf.app import create_main_app
from codaf.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def test_committed_contract_matches_the_code() -> None:
    for rel, text in render_contract().items():
        committed = (ROOT / rel).read_text(encoding="utf-8")
        assert committed == text, f"{rel} is stale: run `uv run --no-sync python scripts/export_openapi.py`"


def test_contract_carries_every_floorplan_view() -> None:
    openapi = json.loads((ROOT / "shared/openapi.json").read_text(encoding="utf-8"))
    views = {"RunsView", "RunView", "ApprovalView", "ConnectionsView", "AgentView",
             "ConversationView", "TurnView"}
    assert views <= set(openapi["components"]["schemas"])
    events = json.loads((ROOT / "shared/events.schema.json").read_text(encoding="utf-8"))
    assert {"RunEventView", "RunEndView", "TurnView", "ApprovalView"} <= set(events["$defs"])


def test_production_serves_no_openapi_document() -> None:
    settings = load_settings(
        {"CODAF_DEV_MODE": "false", "CODAF_OWNER_USER": "owner-42", "CODAF_APP_HOST": "a.example"}
    )
    assert create_main_app(settings=settings).openapi_url is None
