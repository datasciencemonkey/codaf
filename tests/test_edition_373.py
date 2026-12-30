"""#373: the validation app (developer mode off): what exists, what does not, what still works.

The route lists are pinned in ``test_app_and_route_audit.py`` and the flag itself in
``test_config_and_protocols.py``; this file covers the agent and a real boot.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
from tests.agentbricks_support import MODEL, FakeGateway, text
from tests.cred_key_support import FakeSecrets
from tests.test_runtime_boot import (
    APP_SP,
    WS,
    _app_yaml_env,
    _fake_jwks,
    _free_port,
    _serve_until,
)

import codaf.runtime as runtime
from codaf.a2ui.engine import A2UIEngine
from codaf.agentbricks import build_main_agent
from codaf.agentbricks.agent import AgentBricksMainAgent, _TurnState
from codaf.agentbricks.store import AGENTBRICKS_SCHEMA, build_engine
from codaf.api.skills import SKILLS_READ_ONLY
from codaf.app import create_main_app
from codaf.auth.broker import OAuthTokenBundle
from codaf.auth.secure_code import build_secure_code_broker
from codaf.config import ConfigurationError, load_settings
from codaf.developer.agent.part import DeveloperAgent
from codaf.developer.agent.prompt import MAIN_AGENT_SYSTEM_PROMPT
from codaf.editions import load_parts
from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.components import ComponentContext
from codaf.interfaces.main_agent import DEVELOPER_TOOLS, MAIN_AGENT_TOOLS, MainAgentTurn
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.part import ToolWords
from codaf.protocols import FakeCredentialBroker
from codaf.server import serve_app
from codaf.skills.service import SkillsAccess
from codaf.validation.part import ValidationAgent
from codaf.validation.prompt import VALIDATION_SYSTEM_PROMPT
from codaf.worker.loop import FactoryWorker

WS_HOST = "https://ws.cloud.databricks.com"
INSTRUCTIONS = Path(__file__).parent / "fixtures" / "agent-instructions"
TOOL_ORDER = (
    "list_factories", "list_sandboxes", "query_runs", "get_run", "invoke_mcp_tool",
    "draft_tickets", "render_surface", "genie_ask", "dispatch_run", "run_status",
    "read_evidence", "list_skills", "load_skill", "read_skill_files", "get_validation",
    "continue_validation", "propose_validation", "lookup_guidance", "note_product",
)
# #380: in both apps, but the developer instructions stay as they are and do not name them
OF_VALIDATIONS = {
    "get_validation", "continue_validation", "propose_validation", "lookup_guidance",
    "note_product",
}
VALIDATION_TOOLS = {
    "render_surface", "genie_ask", "list_skills", "load_skill", "read_skill_files",
} | OF_VALIDATIONS


def _named_tools(prose: str) -> set[str]:
    return {t for t in MAIN_AGENT_TOOLS if re.search(rf"\b{t}\b", prose)}


@pytest.mark.parametrize("developer_mode", [False, True])
async def test_the_agents_tools_and_instructions_agree_in_each_edition(
    db_conn: psycopg.AsyncConnection, pg_dsn: str, developer_mode: bool
) -> None:
    """What the model is offered is exactly ``tool_names``, and no instruction, tool description
    or route hint names a tool that is off."""
    await db_conn.execute(f"DROP SCHEMA IF EXISTS {AGENTBRICKS_SCHEMA} CASCADE")

    class _Router:
        def __init__(self) -> None:
            self.asked: list[str] = []

        async def decide(self, prompt: str, *, token: str) -> None:
            self.asked.append(prompt)

    router = _Router()
    gateway = FakeGateway([text("Hello.")])
    ctx = ComponentContext(
        settings=SimpleNamespace(developer_mode=developer_mode),
        workspace_host=WS_HOST,
        pool=db_conn,
        cred_store=None,
        owner_workspace_user="o",
        a2ui_engine=A2UIEngine(workspace_host="localhost:8000", db=db_conn),
        ticket_drafter=TicketDrafter(conn=db_conn, workspace_host=WS_HOST),
    )
    parts = [part.agent(ctx) for part in load_parts(ctx.settings)]
    if developer_mode:
        assert isinstance(parts[-1], DeveloperAgent)
        parts[-1]._router = router  # type: ignore[assignment]
    agent = AgentBricksMainAgent(
        conn=db_conn,
        a2ui_engine=ctx.a2ui_engine,
        workspace_host=WS_HOST,
        engine=build_engine(pg_dsn),
        parts=parts,
        model=MODEL,
        transport=gateway.transport,
    )
    # "validated" and "partners": a coding and a Genie signal, so developer mode asks ai_decide
    prompt = "How many partners validated a connector this quarter?"
    try:
        turn = MainAgentTurn(owner_user="o", prompt=prompt, mode="ask_genie", obo_token="tok")
        await agent.run_turn(turn)
    finally:
        await agent.aclose()

    offered = gateway.tool_names()
    assert offered == agent.tool_names
    assert offered == (
        MAIN_AGENT_TOOLS - {"validate_pwaf"} if developer_mode else VALIDATION_TOOLS
    )
    body: dict[str, Any] = gateway.requests[0]["body"]
    system = body["messages"][0]["content"]
    # The whole text and the order of the tools, as reviewed: a change to either shows in the diff
    edition = "developer" if developer_mode else "validation"
    assert f"{system}\n" == (INSTRUCTIONS / f"{edition}.md").read_text(encoding="utf-8")
    assert [t["function"]["name"] for t in body["tools"]] == [
        name for name in TOOL_ORDER if developer_mode or name in VALIDATION_TOOLS
    ]
    assert _named_tools(json.dumps(system)) == (
        offered - OF_VALIDATIONS if developer_mode else offered
    )
    # No validation yet: the developer's turn is what it was, the validation app's says so
    assert len(body["messages"]) == (2 if developer_mode else 3)
    # read_evidence's description names the validate_pwaf validator, which is no tool of its own
    assert _named_tools(json.dumps(body["tools"])) - {"validate_pwaf"} == offered
    # The route kinds describe developer mode's three routes, so only it breaks a tie
    assert router.asked == ([prompt] if developer_mode else [])
    assert developer_mode or [p.route(prompt, token="tok") for p in parts] == [None]


async def test_an_agent_whose_tools_are_not_the_named_ones_runs_no_turn(pg_dsn: str) -> None:
    """The drift check: a part that names a tool it does not build, or builds one it does not
    name, never reaches the model."""
    turn = MainAgentTurn(owner_user="o", prompt="p", mode="m", obo_token="tok")
    for named, built in (({"run_status"}, []), (set(), ["run_status"]), (set(), ["genie_ask"])):
        part = ValidationAgent()
        part.tools = {name: ToolWords(1, "", "") for name in named}
        part.build_tools = lambda *_a, _b=built, **_k: [  # type: ignore[method-assign]
            SimpleNamespace(name=n) for n in _b
        ]
        agent = AgentBricksMainAgent(
            conn=None,  # type: ignore[arg-type]
            a2ui_engine=A2UIEngine(workspace_host="localhost:8000", db=None),
            workspace_host=WS_HOST,
            engine=build_engine(pg_dsn),
            parts=[part],
        )
        state = _TurnState(
            turn=turn, conversation_id="c", instructions="", token="tok", notes=[{}]
        )
        with pytest.raises(RuntimeError, match="drifted"):
            agent._tools_for(state)


def test_the_validation_instructions_name_nothing_the_build_does_not_have() -> None:
    assert MAIN_AGENT_TOOLS - DEVELOPER_TOOLS == VALIDATION_TOOLS
    for gone in ("Sandbox", "Needs you", "the Floor", "Start on", "GitHub"):
        assert gone not in VALIDATION_SYSTEM_PROMPT, gone
    assert "Needs you" in MAIN_AGENT_SYSTEM_PROMPT  # developer mode keeps its own


async def test_the_validation_app_boots_from_app_yaml_with_no_developer_component(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real boot from app.yaml's env: the developer components are never built, no loopback
    socket is bound, and what the owner uses (readiness, the readouts, the chat) works."""
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    gateway = FakeGateway([text("Hello from the validation app.")])

    def _agent_on_the_fake_gateway(ctx: Any) -> Any:
        assert (ctx.sandbox_client, ctx.prepare_worker, ctx.github_vault) == (None, None, None)
        agent = build_main_agent(ctx)
        agent._transport = gateway.transport
        return agent

    def _never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a developer component was built")

    runtime.register_component("main_agent", _agent_on_the_fake_gateway)
    monkeypatch.setattr(
        runtime.COMPONENTS, "load_providers", lambda _modules: None
    )  # their real factories cannot replace the ones below
    for slot in ("sandbox_client", "prepare_worker", "target_resolver", "publisher"):
        runtime.register_component(slot, _never)
    runtime.register_component("broker", build_secure_code_broker)
    # On the classes, so it holds wherever they are built
    for built in (FactoryWorker, GitHubTokenVault, OmnigentHostSupervisor, TicketDrafter):
        monkeypatch.setattr(built, "__init__", _never)

    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute(f"DROP SCHEMA IF EXISTS {AGENTBRICKS_SCHEMA} CASCADE")
        await prep.execute(
            f"DO $$ BEGIN CREATE ROLE \"{APP_SP}\"; EXCEPTION WHEN duplicate_object THEN NULL; "
            "END $$"
        )
    port = _free_port()
    _app_yaml_env(monkeypatch, tmp_path, port)
    # Every developer flag asks to be on; the edition wins
    for name in ("TERMINAL", "OMNIGENT_HOST"):
        monkeypatch.setenv(f"CODAF_ENABLE_{name}", "true")
    monkeypatch.setenv("CODAF_OWNER_USER", "77")
    monkeypatch.setenv("CODAF_JWKS_SUBJECT", "owner@example.com")
    box: list[Any] = []
    task = await _serve_until(
        serve_app(
            load_settings(), pg_dsn, secrets_backend=FakeSecrets(), jwks_verifier=_fake_jwks,
            on_server=box.append,
        ),
        box,
        port,
    )
    owner = {"X-Forwarded-User": f"77@{WS}", "X-Forwarded-Access-Token": "tok:owner@example.com"}
    try:
        names = {t.get_name() for t in asyncio.all_tasks()}
        assert "codaf-tcp" in names and not names & {"codaf-worker", "codaf-path-a-uds"}
        assert box[0].path_a_app is None
        assert not (tmp_path / "s").exists()  # neither the socket nor its directory
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", headers=owner, timeout=20.0
        ) as http:
            ready = await http.get("/api/health/ready")
            assert (ready.status_code, ready.json()["worker"]) == (200, {"configured": False})
            me = (await http.get("/api/me")).json()
            assert me["developer_mode"] is False

            agent = (await http.get("/api/agent")).json()
            assert agent["agent"]["ready"] is True
            assert agent["install"] is None and agent["sandboxes"] is None
            assert agent["worker"] == {"paused": False, "online": None, "last_seen_at": None}
            assert agent["skills_location"]["can_write"] is False
            # No next step this build does not have
            assert agent["skills_location"]["blocked_reason"] == SKILLS_READ_ONLY
            assert (await http.get("/api/skills")).json()["read_only_reason"] == SKILLS_READ_ONLY

            setup = (await http.get("/api/setup/status")).json()
            assert (setup["sandboxes"], setup["injection_judge"]) == (None, None)
            assert setup["databricks_auth_state"] == "INTERACTIVE_OBO_ONLY"

            conn = (await http.get("/api/connections")).json()
            assert conn["databricks"]["background"]["state"] == "unavailable"
            # A Genie answer links to the workspace, so its host stays known without the sign-in
            assert conn["github"]["state"] == "not_set_up"
            assert conn["workspace_host"] == "ws.cloud.databricks.com"
            assert "ws.cloud.databricks.com" in conn["allowed_link_hosts"]

            sent = await http.post(
                "/api/a2ui/turn",
                json={"prompt": "Hello"},
                headers={
                    "Origin": f"https://codaf-{WS}.aws.databricksapps.com",
                    "X-CoDAF-CSRF": me["csrf_token"],
                },
            )
            assert sent.status_code == 202, sent.text
            stream = (await http.get(sent.json()["stream_url"])).text
            assert "Hello from the validation app." in stream and "event: end" in stream
            turns = (await http.get("/api/conversation")).json()["turns"]
            assert [t["status"] for t in turns] == ["done", "done"]
    finally:
        box[0].request_shutdown()
        await asyncio.wait_for(task, 15)


async def test_the_validation_app_never_uses_a_stored_secure_code_session(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install that signed in before it became the validation app: the session is there, no
    route could sign it out, and the broker neither reports nor hands out its token."""
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    later = time.time() + 3600
    seen = {}
    for edition in ("true", "false"):
        settings = load_settings({
            "CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": edition, "CODAF_OWNER_USER": "o",
            "CODAF_ENABLE_TERMINAL": "false",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "s" / "a.sock"),
        })
        async with runtime.bootstrap_runtime(
            settings, dsn=pg_dsn, workspace_host=WS_HOST, cred_key="v1:test-key-373"
        ) as rt:
            if edition == "true":
                await rt.broker.adopt_session(OAuthTokenBundle("stored", "refresh", later, later))
            state = await rt.broker.auth_state()
            try:
                seen[edition] = (state, await rt.broker.get_access_token())
            except RuntimeError as exc:
                seen[edition] = (state, "disabled" if "disabled" in str(exc) else str(exc))
    assert seen["true"][1] == "stored"
    assert seen["false"] == ("INTERACTIVE_OBO_ONLY", "disabled")


async def test_the_validation_app_refuses_to_start_with_a_stored_sign_in(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a later change wires the secure-code broker into the validation app, nothing is served."""
    monkeypatch.setattr(runtime, "_default_broker", build_secure_code_broker)
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "o"})
    served: list[Any] = []
    with pytest.raises(ConfigurationError, match="stored sign-in.*developer mode is off"):
        await asyncio.wait_for(serve_app(settings, pg_dsn, on_server=served.append), 30)
    assert served == []


async def test_the_validation_app_offers_no_skill_write_even_when_signed_in(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """The write routes do not exist there, so signing in is not a step towards one."""

    class _SignedIn:
        async def is_available(self) -> bool:
            return True

        async def access_token(self) -> str:
            return "tok"

    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_conn = db_conn
    app.state.skills_access = SkillsAccess(
        provider=_SignedIn(),  # type: ignore[arg-type]
        workspace_host=WS_HOST,
        transport=httpx.MockTransport(lambda _r: httpx.Response(404, json={})),
    )
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost:8000",
        headers={"X-Forwarded-User": "owner-42"},
    ) as http:
        page = (await http.get("/api/skills")).json()
        assert (page["signed_in"], page["read_only_reason"]) == (True, SKILLS_READ_ONLY)
        location = (await http.get("/api/agent")).json()["skills_location"]
        assert (location["can_write"], location["blocked_reason"]) == (False, SKILLS_READ_ONLY)
