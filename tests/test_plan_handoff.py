"""Issue #106: the plan hand-off, driven by the main agent on real pgserver Postgres.

A turn whose `draft_tickets` call validated ends with a server-built `Next step` section: a
prefilled GitHub new-issue link (built only from the factory's validated repo) and a copyable
canonical Markdown body per ticket. Since #257 there is no sync button (the Floor has no issue
sync): the section says to ask for a run in chat. CoDAF itself never writes to GitHub while
drafting.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import httpx2
import psycopg
import pytest
from tests.agentbricks_support import FakeGateway, text, tool_call

from codaf.a2ui.engine import ALLOWED_ACTIONS, A2UIEngine, A2UIValidationError
from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.agentbricks.prompt import MAIN_AGENT_SYSTEM_PROMPT
from codaf.agentbricks.store import AGENTBRICKS_SCHEMA, build_engine
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.github.client import GitHubClient
from codaf.github.links import MAX_PREFILLED_URL_CHARS, trusted_new_issue_url
from codaf.github.parser import parse_declared_paths, parse_depends_on
from codaf.interfaces.main_agent import MainAgentEventKind, MainAgentTurn
from codaf.llm.plan_handoff import build_plan_handoff_blocks
from codaf.llm.ticket_drafter import TicketDrafter

OWNER = "owner-42"
FID = "f-plan"
REPO = "datasciencemonkey/codaf"
WS_HOST = "ws.cloud.databricks.com"
CLOSING = "Review the tickets above, then file each one on GitHub."

TICKETS: list[dict[str, Any]] = [
    {
        "title": "Add metrics endpoint",
        "goal": "Expose Prometheus counters & p95 latency for the worker.",
        "acceptance_criteria": ["GET /metrics returns 200", "Counters survive a reload"],
        "declared_paths": ["backend/codaf/api/metrics.py", "tests/test_metrics.py"],
        "depends_on": [10],
    },
    {
        "title": "Docs: metrics & SLOs (p95/p99) #2?",
        "goal": "Explain each counter; link the alert runbook.",
        "acceptance_criteria": ["README lists every counter"],
        "declared_paths": ["backend/codaf/METRICS.md"],
        "depends_on": [],
    },
]


PLANNER_BLOCKS = [
    {
        "id": "plan-metrics",
        "component": "Row",
        "children": [
            {"id": "m-count", "component": "Metric", "props": {"label": "Tickets", "value": "2"}}
        ],
    },
    {
        "id": "plan-table",
        "component": "Table",
        "props": {
            "columns": ["Title", "Paths", "Depends On"],
            "rows": [[t["title"], ", ".join(t["declared_paths"]), ""] for t in TICKETS],
        },
    },
    {
        "id": "plan-actions",
        "component": "Row",
        "children": [
            {
                "id": "plan-refine",
                "component": "Button",
                "props": {
                    "label": "Refine scope",
                    "onClick": {
                        "@call": "invoke_codaf_action",
                        "action": "run_genie_followup",
                        "payload": {"prompt": "Refine scope", "mode": "plan_coding"},
                    },
                },
            }
        ],
    },
    # An LLM may not squat on the server-reserved `handoff-` namespace
    {"id": "handoff-fake", "component": "Text", "props": {"text": "LLM-made handoff"}},
]


def _drafter_reply(drafts: list[dict[str, Any]]):
    """The drafter's one Unity Gateway call: the tickets as its JSON-schema output."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert json.loads(request.content.decode("utf-8"))["output_config"]["format"]
        return httpx2.Response(
            200,
            json={
                "id": "msg_draft", "type": "message", "role": "assistant",
                "model": "system.ai.claude-opus-5-5",
                "content": [{"type": "text", "text": json.dumps({"tickets": drafts})}],
                "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 40, "output_tokens": 20},
            },
        )

    return handler


async def _planner_turn(
    db_conn: psycopg.AsyncConnection,
    pg_dsn: str,
    *,
    drafts: list[dict[str, Any]] | None = None,
    render: bool = True,
) -> dict[str, Any]:
    """draft_tickets -> (render_surface) -> closing narration; the turn's final card."""
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute(f"DROP SCHEMA IF EXISTS {AGENTBRICKS_SCHEMA} CASCADE")
    steps = [tool_call("draft_tickets", {"request": "Add metrics", "target_factory_id": FID})]
    if render:
        steps.append(
            tool_call(
                "render_surface",
                {"title": "Plan: metrics", "blocks_json": json.dumps(PLANNER_BLOCKS)},
            )
        )
    steps.append(text(CLOSING))
    gateway = FakeGateway(steps)
    a2ui = A2UIEngine(workspace_host=WS_HOST, db=db_conn)
    drafter = TicketDrafter(
        conn=db_conn,
        workspace_host=f"https://{WS_HOST}",
        transport=httpx2.MockTransport(_drafter_reply(TICKETS if drafts is None else drafts)),
    )
    agent = AgentBricksMainAgent(
        developer_mode=True,
        conn=db_conn,
        ticket_drafter=drafter,
        a2ui_engine=a2ui,
        workspace_host=f"https://{WS_HOST}",
        engine=build_engine(pg_dsn),
        transport=gateway.transport,
    )
    try:
        events = [
            e
            async for e in agent.stream_turn(
                MainAgentTurn(
                    owner_user=OWNER, prompt="Add metrics", mode="plan_coding", factory_id=FID,
                    obo_token="obo-106",
                )
            )
        ]
    finally:
        await agent.aclose()
        await drafter.aclose()
    assert events[-1].payload["outcome"] == "ok"
    [final] = [
        e.payload["envelope"]
        for e in events
        if e.kind == MainAgentEventKind.SURFACE and e.payload.get("final")
    ]
    return final


async def _seed_factory(db_conn: psycopg.AsyncConnection, *, repo: str = REPO) -> None:
    await FactoryRepo(db_conn).upsert_factory(
        factory_id=FID,
        team_id="t1",
        launched_by=OWNER,
        owner=OWNER,
        name="Plan Factory",
        config=FactoryConfig(
            intent="Ship metrics",
            repo=repo,
            allowed_paths=["backend/codaf/**", "tests/**"],
        ),
    )
    await db_conn.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash, paths, depends_on)
        VALUES (%s, 10, 't1', %s, 'Existing prereq', 'h10', ARRAY['backend/codaf/app.py'], '{}')
        """,
        (FID, OWNER),
    )


@pytest.fixture
def github_spy(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record (and refuse) every GitHub HTTP call or issue write made while drafting."""
    calls: list[str] = []
    real_send = httpx.AsyncClient.send

    async def _spy_send(self: httpx.AsyncClient, request: httpx.Request, *a: Any, **kw: Any):
        if "github" in (request.url.host or ""):
            calls.append(str(request.url))
            raise AssertionError(f"GitHub HTTP call during drafting: {request.url}")
        return await real_send(self, request, *a, **kw)

    async def _no_create_issue(*_a: Any, **_kw: Any) -> dict[str, Any]:
        calls.append("GitHubClient.create_issue")
        raise AssertionError("CoDAF must never create GitHub issues while drafting")

    monkeypatch.setattr(httpx.AsyncClient, "send", _spy_send)
    monkeypatch.setattr(GitHubClient, "create_issue", _no_create_issue)
    return calls


def _root(env: dict[str, Any]) -> dict[str, Any]:
    return env["message"]["updateComponents"]["components"][0]


def _walk(node: dict[str, Any]):
    yield node
    for child in node.get("children") or []:
        yield from _walk(child)


def _handoff(env: dict[str, Any]) -> dict[str, Any]:
    section = _root(env)["children"][-1]
    assert section["id"] == "handoff-section"
    return section


def _buttons(node: dict[str, Any], call: str) -> list[dict[str, Any]]:
    return [
        n
        for n in _walk(node)
        if n["component"] == "Button" and (n["props"].get("onClick") or {}).get("@call") == call
    ]


def _codaf_actions(node: dict[str, Any]) -> list[str]:
    return [b["props"]["onClick"]["action"] for b in _buttons(node, "invoke_codaf_action")]


# ---------------------------------------------------------------------------- links & catalog


def test_new_issue_url_is_built_only_from_a_validated_repo() -> None:
    body = "## Goal\nShip it & test it\n\nDepends on: #10\n"
    url = trusted_new_issue_url(REPO, title="Fix a/b & c #1?", body=body)
    assert url is not None
    parsed = urlparse(url)
    assert (parsed.scheme, parsed.hostname, parsed.path) == (
        "https",
        "github.com",
        "/datasciencemonkey/codaf/issues/new",
    )
    assert parse_qs(parsed.query) == {"title": ["Fix a/b & c #1?"], "body": [body]}
    # Spaces are %20 (not "+"), and reserved characters never leak into the query raw
    assert "+" not in parsed.query and "&c" not in parsed.query

    title_only = trusted_new_issue_url(REPO, title="T")
    assert title_only == "https://github.com/datasciencemonkey/codaf/issues/new?title=T"
    assert trusted_new_issue_url(REPO, title="T", host="GHE.Example.com").startswith(
        "https://ghe.example.com/datasciencemonkey/codaf/issues/new?"
    )
    for bad in (None, "", "codaf", "a/b/c", "../x", "evil.com/x?y", "o/n#frag"):
        assert trusted_new_issue_url(bad, title="T") is None
    assert trusted_new_issue_url(REPO, title="T", host="evil.com/x") is None
    assert MAX_PREFILLED_URL_CHARS == 8000


def test_catalog_refuses_the_retired_and_privileged_actions() -> None:
    # #257: the Floor has no factory form or issue sync, so the catalog no longer allows them
    assert not {"open_factory_form", "sync_factory_issues"} & ALLOWED_ACTIONS
    engine = A2UIEngine(workspace_host=WS_HOST)

    def _button(action: str) -> list[dict[str, Any]]:
        return [
            {
                "component": "Button",
                "props": {
                    "label": "Go",
                    "onClick": {
                        "@call": "invoke_codaf_action",
                        "action": action,
                        "payload": {"factory_id": FID},
                    },
                },
            }
        ]

    env = engine.create_structured_surface(
        title="ok", mode="plan_coding", blocks=_button("run_genie_followup")
    )
    assert env["envelope_seq"] == 1
    for privileged in (
        "sync_factory_issues", "open_factory_form", "create_github_issue", "approve_ticket", ""
    ):
        with pytest.raises(A2UIValidationError, match="not allowlisted"):
            engine.create_structured_surface(
                title="bad", mode="plan_coding", blocks=_button(privileged)
            )


def test_system_prompt_explains_file_on_github_and_asking_for_a_run_in_chat() -> None:
    prompt = MAIN_AGENT_SYSTEM_PROMPT
    assert "File on GitHub" in prompt
    assert "A drafted ticket never runs by itself" in prompt and "Needs you" in prompt
    # The screens and the sync button the Floor retired are gone from the prompt (#257)
    assert "Attention Queue" not in prompt and "Sync issues" not in prompt


# ---------------------------------------------------------------------------- handoff builder


def test_oversized_body_falls_back_to_a_title_only_link_and_keeps_the_copyable_body() -> None:
    long_body = "## Goal\n" + ("x" * 9000) + "\n\nDepends on: none\n"
    blocks = build_plan_handoff_blocks(
        repo=REPO,
        drafts=[{"title": "Huge ticket", "body": long_body}],
        github_host="github.com",
        workspace_host=WS_HOST,
    )
    section = blocks[-1]
    links = _buttons(section, "openUrl")
    assert len(links) == 1
    url = links[0]["props"]["onClick"]["url"]
    assert len(url) <= MAX_PREFILLED_URL_CHARS
    assert parse_qs(urlparse(url).query) == {"title": ["Huge ticket"]}
    texts = " ".join(n["props"].get("text", "") for n in _walk(section) if n["component"] == "Text")
    assert "paste the body below" in texts
    code = [n for n in _walk(section) if n["component"] == "CodeBlock"]
    assert [c["props"] for c in code] == [{"code": long_body, "language": "markdown"}]


def test_handoff_skips_links_it_cannot_allowlist_but_keeps_the_body() -> None:
    drafts = [{"title": "T", "body": "## Goal\nG\n\nDepends on: none\n"}]
    # GHES host is not on the openUrl allowlist; a malformed repo cannot be linked at all
    for repo, host in ((REPO, "ghe.example.com"), ("not-a-repo", "github.com")):
        section = build_plan_handoff_blocks(
            repo=repo, drafts=drafts, github_host=host, workspace_host=WS_HOST
        )[-1]
        assert _buttons(section, "openUrl") == []
        assert [n["props"]["code"] for n in _walk(section) if n["component"] == "CodeBlock"] == [
            drafts[0]["body"]
        ]
        assert _codaf_actions(section) == []
    # And the result always validates against the custom catalog
    engine = A2UIEngine(workspace_host=WS_HOST)
    engine.create_structured_surface(
        title="ok",
        mode="plan_coding",
        blocks=build_plan_handoff_blocks(
            repo=REPO, drafts=drafts, github_host="github.com", workspace_host=WS_HOST
        ),
    )


# ---------------------------------------------------------------------------- main agent turns


@pytest.mark.parametrize("render", [True, False])
async def test_a_validated_draft_ends_the_card_with_the_server_built_handoff(
    db_conn: psycopg.AsyncConnection, pg_dsn: str, github_spy: list[str], render: bool
) -> None:
    await _seed_factory(db_conn)
    final = await _planner_turn(db_conn, pg_dsn, render=render)
    # Zero CoDAF-side GitHub writes or HTTP calls while drafting
    assert github_spy == []

    root = _root(final)
    ids = [c["id"] for c in root["children"]]
    if render:
        # The agent's card first, then the closing narration, then the hand-off LAST
        assert root["props"]["title"] == "Plan: metrics"
        assert ids == ["plan-metrics", "plan-table", "plan-actions", "final-narration-md",
                       "handoff-section"]
        assert root["children"][3]["props"]["text"] == CLOSING
        assert "Refine scope" in json.dumps(root)  # the agent's own quick replies survive
    else:
        assert root["props"]["title"] == "PartyFact"  # #272
        assert ids == ["answer-md", "handoff-section"]

    section = _handoff(final)
    assert all(n["id"].startswith("handoff-") for n in _walk(section))
    assert "LLM-made handoff" not in json.dumps(final)
    intro = section["children"][0]["props"]["text"]
    assert "Next step" in intro and f"validate {REPO}:" in intro and "Needs you" in intro
    assert _codaf_actions(section) == []  # no sync button (#257)

    links = _buttons(section, "openUrl")
    assert [b["props"]["label"] for b in links] == ["File on GitHub ↗", "File on GitHub ↗"]
    bodies = [n["props"] for n in _walk(section) if n["component"] == "CodeBlock"]
    for ticket, link, code in zip(TICKETS, links, bodies, strict=True):
        url = link["props"]["onClick"]["url"]
        assert len(url) <= MAX_PREFILLED_URL_CHARS
        parsed = urlparse(url)
        assert (parsed.scheme, parsed.hostname, parsed.path) == (
            "https", "github.com", f"/{REPO}/issues/new",
        )
        query = parse_qs(parsed.query)
        assert query["title"] == [ticket["title"]]
        body = query["body"][0]
        # The prefilled body IS the canonical body, and it round-trips the issue parser
        assert code == {"code": body, "language": "markdown"}
        assert parse_declared_paths(body) == ticket["declared_paths"]
        assert parse_depends_on(body) == ticket["depends_on"]


async def test_no_handoff_when_draft_tickets_fails_validation(
    db_conn: psycopg.AsyncConnection, pg_dsn: str, github_spy: list[str]
) -> None:
    await _seed_factory(db_conn)
    denied = [{**TICKETS[0], "declared_paths": [".github/workflows/ci.yml"]}]
    raw = json.dumps(await _planner_turn(db_conn, pg_dsn, drafts=denied))
    assert '"handoff-' not in raw
    assert "File on GitHub" not in raw
    assert github_spy == []
