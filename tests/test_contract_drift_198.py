"""The committed contract (#198): ``shared/openapi.json`` and ``shared/events.schema.json`` are
exactly what ``scripts/export_openapi.py`` builds from the code, and they carry every
Floorplan view."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.export_openapi import _EXPORT_ENV, REGENERATE, render_contract

from codaf.app import create_main_app
from codaf.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


def test_committed_contract_matches_the_code() -> None:
    for rel, text in render_contract().items():
        committed = (ROOT / rel).read_text(encoding="utf-8")
        assert committed == text, f"{rel} is stale: run `{REGENERATE}`"


def test_the_export_turns_every_feature_on() -> None:
    # #369: the contract describes the whole app, whichever features a build turns off
    assert _EXPORT_ENV.get("CODAF_DEVELOPER_MODE") == "true"
    assert _EXPORT_ENV.get("CODAF_BUILD_VARIANT") == "dev"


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


def test_the_factory_upsert_request_has_no_mcp_services() -> None:
    # #259: no worker loads factory MCP services, so a client never sends them (#257)
    openapi = json.loads((ROOT / "shared/openapi.json").read_text(encoding="utf-8"))
    schemas = openapi["components"]["schemas"]
    config = schemas["UpsertFactoryRequest"]["properties"]["config"]["$ref"].rsplit("/", 1)[-1]
    assert "intent" in schemas[config]["properties"]
    assert "mcp_services" not in schemas[config]["properties"]


def test_the_launch_replies_type_their_run_ids() -> None:
    # #246: the Floor's bay spawn reads these, so the compat check (#204) must guard them
    openapi = json.loads((ROOT / "shared/openapi.json").read_text(encoding="utf-8"))
    schemas = openapi["components"]["schemas"]

    def reply(path: str) -> dict:
        body = openapi["paths"][path]["post"]["responses"]["200"]["content"]["application/json"]
        return schemas[body["schema"]["$ref"].rsplit("/", 1)[-1]]

    ticket = schemas[reply("/api/proposals/{intake_id}/approve")["properties"]["tickets"][
        "items"]["$ref"].rsplit("/", 1)[-1]]
    assert ticket["properties"]["run_id"]["anyOf"] == [{"type": "string"}, {"type": "null"}]
    assert reply("/api/runs/{run_id}/retry")["properties"]["run_id"]["type"] == "string"
