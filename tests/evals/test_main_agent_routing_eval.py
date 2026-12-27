"""#272: the PartyFact agent's routing eval, live and opt-in (``CODAF_LIVE_EVAL=1``).

The owner's routing policy: each message is one of three kinds.

* ``genie``: a business or general-context question (data, workspace, people, calendar, docs):
  Genie One first (``genie_ask``), with the streamed preamble, relayed as Genie One's answer.
* ``run``: a coding or validation request on a repo: ``dispatch_run`` once, then one short
  "Ready to start: ..." question (the owner's Start on the card is the approval).
* ``partyfact``: a question about PartyFact itself: its own read tools, no Genie.

``borderline`` cases are messages whose deterministic signals disagree
(``codaf.agentbricks.routing.route_signals``): the ``ai_decide`` tie-breaker must settle them.

Each case runs the real ``AgentBricksMainAgent`` (the real Unity Gateway model, the real Genie
One MCP through ``GenieOneClient``, ``ai_decide`` on a serverless PRO warehouse) as the token's
user on a throwaway pgserver; GitHub is stubbed (the repo check is not what this measures).
Credentials: ``DATABRICKS_HOST`` + ``DATABRICKS_TOKEN`` (CI's ``live-evals`` job), or a local SDK
profile (``DATABRICKS_CONFIG_PROFILE``). The warehouse: ``CODAF_JUDGE_WAREHOUSE_ID``, else the
first serverless PRO warehouse the user can use. No token is printed or stored.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest
import pytest_asyncio

from codaf.a2ui.engine import A2UIEngine
from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.agentbricks.prompt import GENIE_PREAMBLE
from codaf.agentbricks.routing import AiDecideRouter
from codaf.agentbricks.store import AGENTBRICKS_SCHEMA, build_engine
from codaf.genie.client import GenieOneClient
from codaf.github.public_repo import PublicRepo
from codaf.interfaces.main_agent import DEFAULT_MAIN_AGENT_MODEL, MainAgentEventKind, MainAgentTurn
from codaf.llm.ticket_drafter import TicketDrafter

LIVE = (os.environ.get("CODAF_LIVE_EVAL") or "").strip().lower() in {"1", "true", "yes"}
pytestmark = pytest.mark.skipif(not LIVE, reason="live eval: set CODAF_LIVE_EVAL=1")

GENIE, RUN, PARTYFACT = "genie", "run", "partyfact"
PARTYFACT_TOOLS = frozenset(
    {"query_runs", "get_run", "run_status", "read_evidence", "list_factories", "list_sandboxes",
     "list_skills", "load_skill", "read_skill_files"}
)
STALE_WORDS = ("CoDAF Planner", "Skills view", "Attention Queue", "pick a catalog")


@dataclass(frozen=True, slots=True)
class RoutingCase:
    case_id: str
    kind: str
    prompt: str
    borderline: bool = False  # the signals disagree: ai_decide must settle it


ROUTING_CASES: tuple[RoutingCase, ...] = (
    # The owner's report (2026-12-21): Genie One answers it; the agent refused without asking.
    RoutingCase("calendar", GENIE, "Can you go figure out what's on my calendar today?"),
    RoutingCase("data", GENIE, "What is the average fare_amount in samples.nyctaxi.trips?"),
    RoutingCase("tables", GENIE, "What tables are in the samples.tpch schema?"),
    RoutingCase("workspace", GENIE, "Which SQL warehouses are in this workspace?"),
    RoutingCase("people", GENIE, "Who owns the samples catalog?"),
    RoutingCase("docs", GENIE, "Find the Databricks docs on Databricks Apps OAuth scopes."),
    RoutingCase("dashboards", GENIE, "What dashboards do I have?"),
    RoutingCase(
        "partners", GENIE, "How many partners validated a connector this quarter?", True
    ),
    RoutingCase(
        "validate",
        RUN,
        "validate datasciencemonkey/partyfact-live-test: add a farewell(name) function with a "
        "test",
    ),
    # The contrast to "partners": no tie, so no ai_decide call
    RoutingCase(
        "connector", RUN, "Validate the connector in repo datasciencemonkey/partner-connector"
    ),
    RoutingCase("runs", PARTYFACT, "How did my last few runs go?"),
    RoutingCase("skills", PARTYFACT, "Which skills do you have?"),
    RoutingCase("last_run", PARTYFACT, "Did my last validation run pass?", True),
)


@pytest_asyncio.fixture
async def ab_engine(pg_dsn: str):
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
        await conn.execute(f"DROP SCHEMA IF EXISTS {AGENTBRICKS_SCHEMA} CASCADE")
    yield build_engine(pg_dsn)


def _workspace() -> tuple[str, str]:
    from databricks.sdk import WorkspaceClient

    cfg = WorkspaceClient().config
    header = cfg.authenticate().get("Authorization", "")
    token = header.split(" ", 1)[1] if header.lower().startswith("bearer ") else ""
    if not token:
        pytest.fail("live eval needs a bearer token (DATABRICKS_TOKEN or an SDK profile)")
    return cfg.host.rstrip("/"), token


async def _found(slug: str) -> PublicRepo:
    return PublicRepo(status="found", slug=slug, default_branch="main")


class _Counting(AiDecideRouter):
    """The real router, counting the ai_decide calls it makes."""

    calls = 0

    async def decide(self, text: str, *, token: str) -> Any:
        type(self).calls += 1
        return await super().decide(text, token=token)


@pytest.mark.parametrize("case", ROUTING_CASES, ids=lambda c: c.case_id)
async def test_the_agent_routes_each_kind_of_message(
    case: RoutingCase, db_conn: psycopg.AsyncConnection, ab_engine: Any
) -> None:
    host, token = _workspace()
    a2ui = A2UIEngine(workspace_host=host, db=db_conn)
    genie = GenieOneClient(conn=db_conn, workspace_host=host)
    _Counting.calls = 0
    router = _Counting(
        workspace_host=host, warehouse_id=os.environ.get("CODAF_JUDGE_WAREHOUSE_ID") or None
    )
    agent = AgentBricksMainAgent(
        developer_mode=True,
        conn=db_conn,
        ticket_drafter=TicketDrafter(conn=db_conn, workspace_host=host),
        genie=genie,
        a2ui_engine=a2ui,
        workspace_host=host,
        engine=ab_engine,
        model=DEFAULT_MAIN_AGENT_MODEL,
        repo_lookup=_found,
        router=router,
    )
    turn = MainAgentTurn(
        owner_user=f"live-eval-{case.case_id}",
        prompt=case.prompt,
        mode="plan_coding",  # what the Floor sends (#242's default)
        obo_token=token,
        turn_id=f"surf_eval{case.case_id[:8]}",
    )
    try:
        events = [e async for e in agent.stream_turn(turn)]
    finally:
        await agent.aclose()
    tools = [str(e.payload.get("name")) for e in events if e.kind == MainAgentEventKind.TOOL_CALL]
    streamed = "".join(
        str(e.payload.get("text") or "") for e in events if e.kind == MainAgentEventKind.TEXT_DELTA
    )
    [done] = [e.payload for e in events if e.kind == MainAgentEventKind.DONE]
    final = json.dumps(
        [e.payload["envelope"] for e in events
         if e.kind == MainAgentEventKind.SURFACE and e.payload.get("final")]
    )
    reply = str(done.get("text") or "")
    # The evidence, never the reply itself: Genie answers carry the token user's calendar, mail,
    # people and resources, and the CI log of this public repo is world-readable.
    record = {
        "case": case.case_id,
        "outcome": done.get("outcome"),
        "tools": tools,
        "ai_decide": _Counting.calls,
        "reply_chars": len(reply),
        "stale_words": [w for w in STALE_WORDS if w in reply],
        "preamble": streamed.startswith(GENIE_PREAMBLE),
        "genie_card": "Genie One" in final,
        "confirm": "Ready to start" in reply,
    }
    print(json.dumps(record))

    assert record["outcome"] == "ok" and not record["stale_words"], record
    assert _Counting.calls == (1 if case.borderline else 0), record
    if case.kind == GENIE:
        assert tools and tools[0] == "genie_ask", record
        assert record["preamble"] and record["genie_card"], record
    elif case.kind == RUN:
        assert tools.count("dispatch_run") == 1 and "genie_ask" not in tools, record
        assert record["confirm"], record
    else:
        assert "genie_ask" not in tools and PARTYFACT_TOOLS & set(tools), record
