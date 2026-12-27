"""The main agent's own tools in both apps (#182, spec §5.1 table).

* **Genie One** (#221): ``genie_ask`` is the agent's own tool (``build_genie_tool``), so the agent
  routes data questions itself: no modes, and its turns land in ``codaf.turns``.
* **Skills** (#187, ``build_skills_tools``), read-only: the built-in skills from the app bundle
  since #264, plus the owner's Unity Catalog skills through the Skills MCP.

``render_surface`` is in ``codaf.agentbricks.bounded``; the developer app's tools are in
``codaf.developer.agent``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from agents import FunctionTool, RunContextWrapper

from codaf.a2ui.engine import A2UIValidationError
from codaf.agentbricks.bounded import MAX_TOOL_RESULT_BYTES, cap_tool_result, redact
from codaf.db.pool import DbTarget
from codaf.genie.client import GenieAuthRequiredError, build_genie_a2ui_blocks, mcp_http_status
from codaf.memory.conversation import load_genie_conversation, save_genie_conversation
from codaf.skills.mcp import skills_tool_call

logger = logging.getLogger(__name__)


def json_tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
    fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    secrets: tuple[str, ...] = (),
    max_bytes: int = MAX_TOOL_RESULT_BYTES,
) -> FunctionTool:
    async def _invoke(_ctx: RunContextWrapper[Any], raw_args: str) -> str:
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError as exc:
            return json.dumps({"error": f"Invalid tool arguments: {exc.msg}"})
        if not isinstance(args, dict):
            return json.dumps({"error": "Tool arguments must be a JSON object"})
        try:
            text = json.dumps(await fn(args), default=str)
            return redact(cap_tool_result(text, max_bytes=max_bytes), secrets)
        except (TypeError, ValueError) as exc:
            return redact(json.dumps({"error": str(exc)}), secrets)
        except Exception as exc:  # e.g. a database error: a type name only, never its text
            return json.dumps({"error": f"{name} failed ({type(exc).__name__})"})

    return FunctionTool(
        name=name,
        description=description,
        params_json_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": required,
        },
        on_invoke_tool=_invoke,
        strict_json_schema=False,
    )


# #264: list_skills carries the 57 built-in skills (about 7.3 KiB, one short line each) plus the
# owner's Unity Catalog list; the default cap would cut the list, and its UC half, mid-JSON.
LIST_SKILLS_MAX_BYTES = 16 * 1024
# Poll until Genie One is done: about 3 minutes (the backoff caps each wait at 3 s). Live
# (#272, 2026-12-21): most answers took 10–50 s, a jobs question 93 s, near the old ~100 s.
GENIE_MAX_POLLS = 60
GENIE_POLL_INTERVAL_SECONDS = 0.5
# A continued Genie conversation that is gone or expired; anything else is never asked twice
_STALE_GENIE_STATUSES = frozenset({400, 404, 410})
_GENIE_ANSWERED = (
    "PartyFact already shows this answer to the owner as a Genie One card (text, table, SQL): "
    "reply with a short summary that says it comes from Genie One, never a copy of the table. "
    "If the answer says Genie One can't answer, tell the owner you asked Genie One and what it "
    "said."
)
_GENIE_NO_ANSWER = (
    "Genie One could not answer this time. Tell the owner you asked Genie One and why it "
    "could not answer, in plain words; never say you have no tool for it."
)
_GENIE_STILL_WORKING = (
    "Genie One is still working on this. Tell the owner you asked Genie One, that it is still "
    "working, and that the Genie One card links to the thread where its answer will appear."
)
_GENIE_SIGN_IN = (
    "Tell the owner you tried to ask Genie One, and that it needs them to sign in to "
    "Databricks again first."
)
_GENIE_DONE = frozenset({"completed", "failed", "cancelled"})


def genie_note(status: str) -> str:
    """#272: how the agent relays each Genie outcome. Never "I have no tool for that"."""
    if status == "completed":
        return _GENIE_ANSWERED
    if status == "auth_required":
        return _GENIE_SIGN_IN
    if status in _GENIE_DONE or status in {"genie_error", "unavailable"}:
        return _GENIE_NO_ANSWER
    return _GENIE_STILL_WORKING


def build_genie_tool(
    conn: DbTarget,
    *,
    genie: Any,
    a2ui: Any,
    owner_user: str,
    team_id: str,
    mode: str,
    factory_id: str | None,
    obo_token: str | None,
    conversation_id: str,
    emitted: list[dict[str, Any]],
    secrets: tuple[str, ...] = (),
) -> FunctionTool:
    """#221: Genie One as the main agent's own tool (there are no modes any more).

    Same OBO rule as the route's old direct call: ``obo_token`` is the request's, and the
    client falls back to the secure-code session only when there is none. The owner's one
    conversation continues one Genie conversation (its id on ``codaf.conversations``); a stale
    one (400/404/410) is replaced once with a fresh one. Genie's answer becomes its usual card
    (``build_genie_a2ui_blocks``) and goes back to the model as untrusted tool output.
    """

    async def _ask_once(question: str, genie_conversation: str | None) -> dict[str, Any]:
        return await genie.ask_and_poll(
            question=question,
            team_id=team_id,
            owner_user=owner_user,
            factory_id=factory_id,
            obo_token=obo_token,
            conversation_id=genie_conversation,
            max_polls=GENIE_MAX_POLLS,
            poll_interval_seconds=GENIE_POLL_INTERVAL_SECONDS,
        )

    async def _ask(args: dict[str, Any]) -> dict[str, Any]:
        res = await _answer(args)
        return {**res, "note": genie_note(str(res.get("status") or ""))}

    async def _answer(args: dict[str, Any]) -> dict[str, Any]:
        question = str(args.get("question") or "").strip()
        if not question:
            raise ValueError("question is required")
        if genie is None:
            return {"status": "unavailable", "reason": "Genie One is not wired in this app"}
        prior = await load_genie_conversation(
            conn, owner=owner_user, conversation_id=conversation_id
        )
        try:
            try:
                res = await _ask_once(question, prior)
            except RuntimeError as exc:
                if not prior or mcp_http_status(exc) not in _STALE_GENIE_STATUSES:
                    raise
                logger.warning(
                    "Genie conversation failed (HTTP %s); asking in a new one", mcp_http_status(exc)
                )
                res = await _ask_once(question, None)
        except GenieAuthRequiredError:
            return {"status": "auth_required", "detail": "Genie One needs a Databricks sign-in."}
        except RuntimeError as exc:  # every MCP failure; capped, and redacted by json_tool
            return {
                "status": "genie_error",
                "http_status": mcp_http_status(exc),
                "detail": redact(str(exc), secrets)[:300],  # redact first: a cut token stays
            }
        except httpx.HTTPError as exc:
            return {
                "status": "genie_error",
                "detail": f"Genie One unreachable ({type(exc).__name__})",
            }
        new_conversation = str(res.get("conversation_id") or "").strip()
        if new_conversation and new_conversation != prior:
            await save_genie_conversation(
                conn,
                owner=owner_user,
                conversation_id=conversation_id,
                genie_conversation_id=new_conversation,
            )
        try:
            emitted.append(
                a2ui.create_structured_surface(
                    title="Genie One", mode=mode, blocks=build_genie_a2ui_blocks(res)
                )
            )
        except A2UIValidationError:
            logger.warning("Genie One card failed validation; the agent still gets the answer")
        return res

    return json_tool(
        "genie_ask",
        # #272: read as data-only, this description let the agent refuse a calendar question
        # that Genie One answers (live: calendar, people, docs, dashboards, jobs, data).
        "Ask Databricks Genie One, read-only and as the owner. It answers business and "
        "general-context questions: the owner's data, metrics, tables, dashboards, jobs and "
        "workspace, people, their calendar and mail, and docs. Call it first for any question "
        "your PartyFact tools don't cover, and never refuse before it has tried. Follow-ups "
        "continue the same Genie conversation.",
        {
            "question": {
                "type": "string",
                "description": "The owner's question, in their own words.",
            }
        },
        ["question"],
        _ask,
        secrets,
    )


def build_skills_tools(
    conn: DbTarget,
    *,
    owner_user: str,
    token: str,
    workspace_host: str,
    transport: httpx.AsyncBaseTransport | None = None,
    secrets: tuple[str, ...] = (),
) -> list[FunctionTool]:
    """#187: ``list_skills`` / ``load_skill`` / ``read_skill_files``, read-only.

    The built-in skills come straight from the app bundle (#264); the rest from the owner's UC
    skills schema over the Skills MCP (``codaf.skills.mcp``).
    """

    def _tool(name: str) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
        async def _run(args: dict[str, Any]) -> dict[str, Any]:
            return await skills_tool_call(
                conn, owner_user=owner_user, token=token, workspace_host=workspace_host,
                transport=transport, tool=name, args=args,
            )

        return _run

    name_prop = {"name": {"type": "string", "description": "Skill name from list_skills."}}
    return [
        json_tool(
            "list_skills",
            "List the skills you can load: PartyFact's built-in skills (name and a short "
            "description) and the owner's Unity Catalog skills.",
            {},
            [],
            _tool("list_skills"),
            secrets,
            max_bytes=LIST_SKILLS_MAX_BYTES,
        ),
        json_tool(
            "load_skill",
            "Load one skill's SKILL.md. Use it when a skill's description matches the task. A"
            " long one comes a page at a time: while next_offset is not null, call again with"
            " that offset to read the rest.",
            {
                **name_prop,
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "The next_offset of the page before; leave it out to start.",
                },
            },
            ["name"],
            _tool("load_skill"),
            secrets,
        ),
        json_tool(
            "read_skill_files",
            "Read files a loaded SKILL.md refers to (paths relative to the skill, at most 10).",
            {
                **name_prop,
                "paths": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
            },
            ["name", "paths"],
            _tool("read_skill_files"),
            secrets,
        ),
    ]
