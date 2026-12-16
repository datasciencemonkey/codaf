"""Issue #106: Plan Coding hand-off on real pgserver Postgres.

A successful `plan_coding` `draft_tickets` turn ends with a server-built `Next step` section:
a prefilled GitHub new-issue link (built only from the factory's validated repo), a copyable
canonical Markdown body and ONE `sync_factory_issues` button. CoDAF itself never writes to
GitHub while drafting, and one prompt still persists exactly one surface (#100).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import httpx2
import psycopg
import pytest
from fastapi import FastAPI

from codaf.a2ui.engine import ALLOWED_ACTIONS, A2UIEngine, A2UIValidationError
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.github.client import GitHubClient
from codaf.github.links import MAX_PREFILLED_URL_CHARS, trusted_new_issue_url
from codaf.github.parser import parse_declared_paths, parse_depends_on
from codaf.llm.orchestrator import (
    DEFAULT_ORCHESTRATOR_MODEL,
    STATIC_ORCHESTRATOR_SYSTEM_PROMPT,
    AnthropicOrchestrator,
)
from codaf.llm.plan_handoff import build_plan_handoff_blocks
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore

OWNER = "owner-42"
FID = "f-plan"
REPO = "datasciencemonkey/codaf"
BASE_URL = "http://localhost:8000"
WS_HOST = "ws.cloud.databricks.com"
CLOSING = "Review the tickets above, then file each one on GitHub."
SYNC_LABEL = "Sync issues into Attention Queue"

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


def _message(content: list[dict[str, Any]], stop_reason: str) -> dict[str, Any]:
    return {
        "id": "msg_handoff",
        "type": "message",
        "role": "assistant",
        "model": DEFAULT_ORCHESTRATOR_MODEL,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 40, "output_tokens": 20},
    }


def _tool_use(name: str, tool_input: dict[str, Any]) -> httpx2.Response:
    block = {"type": "tool_use", "id": f"toolu_{name}", "name": name, "input": tool_input}
    return httpx2.Response(200, json=_message([block], "tool_use"))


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


def _planner_handler(
    *,
    drafts: list[dict[str, Any]] | None = None,
    render: bool = True,
    seen: list[str] | None = None,
):
    """draft_tickets -> (render_surface) -> closing narration, per prompt."""
    payload = {"tickets": drafts if drafts is not None else TICKETS}

    def handler(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(str(request.url))
        body = json.loads(request.content.decode("utf-8"))
        if (body.get("output_config") or {}).get("format"):
            text = json.dumps(payload)
            return httpx2.Response(200, json=_message([{"type": "text", "text": text}], "end_turn"))
        msgs = body["messages"]
        last = msgs[-1]
        answered = isinstance(last.get("content"), list) and any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in last["content"]
        )
        if not answered:
            return _tool_use("draft_tickets", {"request": "Add metrics", "target_factory_id": FID})
        prev_tools = [
            b.get("name")
            for b in msgs[-2]["content"]
            if isinstance(b, dict) and b.get("type") == "tool_use"
        ]
        if render and prev_tools == ["draft_tickets"]:
            return _tool_use(
                "render_surface",
                {"title": "Plan: metrics", "blocks_json": json.dumps(PLANNER_BLOCKS)},
            )
        return httpx2.Response(
            200, json=_message([{"type": "text", "text": CLOSING}], "end_turn")
        )

    return handler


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


def _orchestrator(
    db_conn: psycopg.AsyncConnection, handler, *, engine: A2UIEngine | None = None
) -> AnthropicOrchestrator:
    return AnthropicOrchestrator(
        conn=db_conn,
        workspace_host=f"https://{WS_HOST}",
        a2ui_engine=engine or A2UIEngine(workspace_host=WS_HOST, db=db_conn),
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(handler),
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


def _sync_buttons(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        b
        for b in _buttons(node, "invoke_codaf_action")
        if b["props"]["onClick"]["action"] == "sync_factory_issues"
    ]


async def _surface_ids(db_conn: psycopg.AsyncConnection, conv_id: str) -> list[str]:
    cur = await db_conn.execute(
        "SELECT DISTINCT surface_id FROM codaf.a2ui_surfaces WHERE conversation_id = %s",
        (conv_id,),
    )
    return sorted(str(r[0]) for r in await cur.fetchall())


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


def test_catalog_allows_sync_factory_issues_and_still_rejects_unknown_actions() -> None:
    assert "sync_factory_issues" in ALLOWED_ACTIONS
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
        title="ok", mode="plan_coding", blocks=_button("sync_factory_issues")
    )
    assert env["envelope_seq"] == 1
    for privileged in ("create_github_issue", "approve_ticket", ""):
        with pytest.raises(A2UIValidationError, match="not allowlisted"):
            engine.create_structured_surface(
                title="bad", mode="plan_coding", blocks=_button(privileged)
            )


def test_system_prompt_explains_file_on_github_then_sync() -> None:
    prompt = STATIC_ORCHESTRATOR_SYSTEM_PROMPT
    assert "filed on GitHub" in prompt
    assert "Sync issues into Attention Queue" in prompt
    assert "Attention Queue" in prompt
    # The old wording implied an approval path that does not exist for unfiled drafts
    assert "once the owner approves them in the Control Plane" not in prompt


# ---------------------------------------------------------------------------- handoff builder


def test_oversized_body_falls_back_to_a_title_only_link_and_keeps_the_copyable_body() -> None:
    long_body = "## Goal\n" + ("x" * 9000) + "\n\nDepends on: none\n"
    blocks = build_plan_handoff_blocks(
        factory_id=FID,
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


def test_handoff_skips_links_it_cannot_allowlist_but_keeps_body_and_sync() -> None:
    drafts = [{"title": "T", "body": "## Goal\nG\n\nDepends on: none\n"}]
    # GHES host is not on the openUrl allowlist; a malformed repo cannot be linked at all
    for repo, host in ((REPO, "ghe.example.com"), ("not-a-repo", "github.com")):
        section = build_plan_handoff_blocks(
            factory_id=FID, repo=repo, drafts=drafts, github_host=host, workspace_host=WS_HOST
        )[-1]
        assert _buttons(section, "openUrl") == []
        assert [n["props"]["code"] for n in _walk(section) if n["component"] == "CodeBlock"] == [
            drafts[0]["body"]
        ]
        assert len(_sync_buttons(section)) == 1
    # And the result always validates against the custom catalog
    engine = A2UIEngine(workspace_host=WS_HOST)
    engine.create_structured_surface(
        title="ok",
        mode="plan_coding",
        blocks=build_plan_handoff_blocks(
            factory_id=FID, repo=REPO, drafts=drafts, github_host="github.com",
            workspace_host=WS_HOST,
        ),
    )


# ---------------------------------------------------------------------------- orchestrator turns


async def test_plan_coding_draft_appends_server_built_handoff_after_narration(
    db_conn: psycopg.AsyncConnection, github_spy: list[str]
) -> None:
    await _seed_factory(db_conn)
    seen: list[str] = []
    orch = _orchestrator(db_conn, _planner_handler(seen=seen))
    res = await orch.run_turn(
        owner_user=OWNER, mode="plan_coding", prompt="Add metrics", factory_id=FID,
        obo_token="obo-106",
    )
    assert res.outcome == "ok"

    # Zero CoDAF-side GitHub writes or HTTP calls: only the Unity AI Gateway was reached
    assert github_spy == []
    assert seen and all(u.startswith(f"https://{WS_HOST}/ai-gateway/") for u in seen)

    root = _root(res.envelope)
    assert root["props"]["title"] == "Plan: metrics"
    ids = [c["id"] for c in root["children"]]
    # LLM card first, then the closing narration, then the server-built hand-off LAST
    assert ids == ["plan-metrics", "plan-table", "plan-actions", "final-narration-md",
                   "handoff-section"]
    assert root["children"][3]["props"]["text"] == CLOSING

    section = _handoff(res.envelope)
    assert all(n["id"].startswith("handoff-") for n in _walk(section))
    assert "LLM-made handoff" not in json.dumps(res.envelope)
    assert "Next step" in json.dumps(section)

    links = _buttons(section, "openUrl")
    assert [b["props"]["label"] for b in links] == ["File on GitHub ↗", "File on GitHub ↗"]
    bodies = [n["props"] for n in _walk(section) if n["component"] == "CodeBlock"]
    assert len(bodies) == 2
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
        # The prefilled body IS the canonical body, and it round-trips the sync parser
        assert code == {"code": body, "language": "markdown"}
        assert parse_declared_paths(body) == ticket["declared_paths"]
        assert parse_depends_on(body) == ticket["depends_on"]

    syncs = _sync_buttons(root)
    assert len(syncs) == 1
    assert syncs[0]["props"]["label"] == SYNC_LABEL
    assert syncs[0]["props"]["onClick"]["payload"] == {"factory_id": FID}
    assert section["children"][-1]["children"] == [syncs[0]]
    # The LLM's own quick replies survive
    assert "Refine scope" in json.dumps(root)

    # One prompt, one persisted surface (#100)
    assert await _surface_ids(db_conn, res.conversation_id) == [res.envelope["surface_id"]]


async def test_handoff_is_appended_even_when_the_llm_renders_no_card(
    db_conn: psycopg.AsyncConnection, github_spy: list[str]
) -> None:
    await _seed_factory(db_conn)
    orch = _orchestrator(db_conn, _planner_handler(render=False))
    res = await orch.run_turn(
        owner_user=OWNER, mode="plan_coding", prompt="Add metrics", factory_id=FID,
        obo_token="obo-106",
    )
    root = _root(res.envelope)
    assert root["props"]["title"] == "CoDAF Planner"
    assert [c["id"] for c in root["children"]] == ["answer-md", "handoff-section"]
    assert root["children"][0]["props"]["text"] == CLOSING
    assert len(_buttons(_handoff(res.envelope), "openUrl")) == 2
    assert len(_sync_buttons(root)) == 1
    assert github_spy == []


async def test_no_handoff_on_ask_genie_turns(
    db_conn: psycopg.AsyncConnection, github_spy: list[str]
) -> None:
    await _seed_factory(db_conn)
    orch = _orchestrator(db_conn, _planner_handler())
    res = await orch.run_turn(
        owner_user=OWNER, mode="ask_genie", prompt="Add metrics", factory_id=FID,
        obo_token="obo-106",
    )
    raw = json.dumps(res.envelope)
    assert '"handoff-' not in raw
    assert "sync_factory_issues" not in raw
    assert github_spy == []


async def test_no_handoff_when_draft_tickets_fails_validation(
    db_conn: psycopg.AsyncConnection, github_spy: list[str]
) -> None:
    await _seed_factory(db_conn)
    denied = [{**TICKETS[0], "declared_paths": [".github/workflows/ci.yml"]}]
    orch = _orchestrator(db_conn, _planner_handler(drafts=denied))
    res = await orch.run_turn(
        owner_user=OWNER, mode="plan_coding", prompt="Edit CI", factory_id=FID,
        obo_token="obo-106",
    )
    assert res.outcome == "ok"
    raw = json.dumps(res.envelope)
    assert '"handoff-' not in raw
    assert "sync_factory_issues" not in raw
    assert "File on GitHub" not in raw
    assert github_spy == []
    assert await _surface_ids(db_conn, res.conversation_id) == [res.envelope["surface_id"]]


# ---------------------------------------------------------------------------- async API (#100)


def _build_app(db_conn: psycopg.AsyncConnection) -> FastAPI:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": OWNER})
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    engine = A2UIEngine(workspace_host=WS_HOST, db=db_conn)
    app.state.db_conn = db_conn
    app.state.a2ui_engine = engine
    app.state.orchestrator = _orchestrator(db_conn, _planner_handler(), engine=engine)
    return app


def _headers(app: FastAPI) -> dict[str, str]:
    return {
        "X-Forwarded-User": OWNER,
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": issue_csrf_token(app.state.settings.csrf_secret, OWNER),
        "X-Forwarded-Access-Token": "obo-106",
    }


async def test_async_plan_coding_persists_one_surface_per_prompt_with_the_handoff(
    db_conn: psycopg.AsyncConnection, github_spy: list[str]
) -> None:
    await _seed_factory(db_conn)
    app = _build_app(db_conn)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        started: list[dict[str, Any]] = []
        conv_id = None
        for prompt in ("Add metrics", "Split it smaller"):
            resp = await client.post(
                "/api/a2ui/turn",
                json={
                    "mode": "plan_coding",
                    "prompt": prompt,
                    "factory_id": FID,
                    "conversation_id": conv_id,
                    "async_mode": True,
                },
                headers=_headers(app),
            )
            assert resp.status_code == 202, resp.text
            for task in list(getattr(app.state, "a2ui_turn_tasks", ())):
                await asyncio.wait_for(task, timeout=5.0)
            started.append(resp.json())
            conv_id = resp.json()["conversation_id"]

        assert await _surface_ids(db_conn, conv_id) == sorted(s["surface_id"] for s in started)
        det = await client.get(f"/api/a2ui/conversations/{conv_id}", headers=_headers(app))
        turns = det.json()["turns"]
        assert [t["surface_id"] for t in turns] == [s["surface_id"] for s in started]
        for turn in turns:
            section = _handoff(turn["envelope"])
            assert len(_buttons(section, "openUrl")) == 2
            assert len(_sync_buttons(_root(turn["envelope"]))) == 1

        # The WebAuthn-exempt event route never syncs GitHub for this action: the browser
        # handles it client-side through the guarded sync route.
        last_sid = turns[-1]["surface_id"]
        surf = app.state.a2ui_engine.get_surface(last_sid)
        ev = await client.post(
            "/api/a2ui/event",
            json={
                "surface_id": last_sid,
                "expected_seq": surf.current_seq,
                "action": "sync_factory_issues",
                "payload": {"factory_id": FID},
            },
            headers=_headers(app),
        )
        assert ev.status_code == 200, ev.text
        assert ev.json() == {"ok": True, "action": "sync_factory_issues", "surface_id": last_sid}
    assert github_spy == []
