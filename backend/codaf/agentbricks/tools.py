"""MainAgent tools for the embedded Agent Bricks agent (#182, spec §5.1 table).

* **Parity tools** (``render_surface``, ``draft_tickets``, ``list_factories``, ``query_runs``,
  ``get_run``, ``list_sandboxes``, ``genie_ask``, ``invoke_mcp_tool``) are the orchestrator's own
  bounded tool closures, bridged unchanged into OpenAI Agents SDK ``FunctionTool``s: same names,
  same JSON schemas, same per-turn context (owner, OBO token, A2UI engine, read allowlist and
  write-approval queue). Parity is by construction; their rules are tested in
  ``tests/test_orchestrator*.py`` and ``tests/test_genie_and_a2ui.py``.
* **New tools**: ``dispatch_run`` (records a pending launch only; never approves, launches, or
  changes a Gate input), ``run_status`` (read-only), ``read_evidence`` (the stored evidence
  pack summary, #187), and the read-only Skills MCP tools (#187, ``build_skills_tools``).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from agents import FunctionTool, RunContextWrapper

from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import (
    MAIN_AGENT_INTAKE_SOURCE,
    MAX_PENDING_PROPOSALS,
    MAX_PROPOSAL_ISSUES,
    FactoryRepo,
    IntakeRepo,
)
from codaf.evidence.store import load_evidence_summary
from codaf.llm.orchestrator import cap_tool_result
from codaf.skills.mcp import skills_tool_call

DISPATCH_SOURCE = MAIN_AGENT_INTAKE_SOURCE
MAX_DISPATCH_ISSUES = MAX_PROPOSAL_ISSUES


REDACTED = "[REDACTED]"


def redact(text: str, secrets: tuple[str, ...]) -> str:
    """Remove the turn's credentials from anything handed back to the model (and so stored)."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return text


def bridge_beta_tool(beta_tool: Any, *, secrets: tuple[str, ...] = ()) -> FunctionTool:
    """Expose an Anthropic ``@beta_async_tool`` closure as an Agents SDK ``FunctionTool``.

    Results and errors are redacted of ``secrets`` (the turn's OBO/broker token), because an
    upstream error can echo a bearer and tool output lands in the session store.
    """
    spec = beta_tool.to_dict()

    async def _invoke(_ctx: RunContextWrapper[Any], raw_args: str) -> str:
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError as exc:
            return json.dumps({"error": f"Invalid tool arguments: {exc.msg}"})
        if not isinstance(args, dict):
            return json.dumps({"error": "Tool arguments must be a JSON object"})
        try:
            result = await beta_tool.call(args)
        except Exception as exc:  # same contract as the orchestrator loop: errors go to the model
            return redact(json.dumps({"error": str(exc)}), secrets)
        text = result if isinstance(result, str) else json.dumps(result, default=str)
        return redact(text, secrets)

    return FunctionTool(
        name=str(spec["name"]),
        description=str(spec.get("description") or ""),
        params_json_schema=dict(spec["input_schema"]),
        on_invoke_tool=_invoke,
        strict_json_schema=False,
    )


def _json_tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
    fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    secrets: tuple[str, ...] = (),
) -> FunctionTool:
    async def _invoke(_ctx: RunContextWrapper[Any], raw_args: str) -> str:
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError as exc:
            return json.dumps({"error": f"Invalid tool arguments: {exc.msg}"})
        if not isinstance(args, dict):
            return json.dumps({"error": "Tool arguments must be a JSON object"})
        try:
            return redact(cap_tool_result(json.dumps(await fn(args), default=str)), secrets)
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


async def dispatch_run(
    conn: DbTarget, *, owner_user: str, factory_id: str, issues: list[int]
) -> dict[str, Any]:
    """Record a pending launch for the owner to approve. Never approves, launches or gates.

    Writes exactly one ``codaf.intake`` row (``source='main_agent'``, ``state='queued'``; an
    identical queued request is reused). It never touches ``codaf.tickets`` approvals,
    ``codaf.runs``, factory config, or any other Gate input, and never wakes the worker. The
    owner still approves each ticket in the Attention Queue, and the 6-check Gate runs as today.
    """
    fid = (factory_id or "").strip()
    if not isinstance(issues, list) or any(type(i) is not int for i in issues):
        # No coercion (#184 review): "78" or True must not become a different issue list
        raise ValueError("issues must be a list of integer issue numbers")
    wanted = sorted(set(issues))
    if not fid:
        raise ValueError("factory_id is required")
    if not wanted or len(wanted) > MAX_DISPATCH_ISSUES or any(i <= 0 for i in wanted):
        raise ValueError(f"issues must be 1 to {MAX_DISPATCH_ISSUES} positive issue numbers")
    body = json.dumps({"action": "launch", "issues": wanted}, sort_keys=True)
    async with acquire_connection(conn) as db:
        factory = await FactoryRepo(db).get_factory(fid)
        if factory is None:
            return {"status": "factory_not_found", "factory_id": fid}
        cur = await db.execute(
            """
            SELECT issue_number, approved_by IS NOT NULL AND approved_body_hash = body_hash
            FROM codaf.tickets
            WHERE factory_id = %s AND issue_number = ANY(%s::int[])
            """,
            (fid, wanted),
        )
        known = {int(r[0]): bool(r[1]) for r in await cur.fetchall()}
        if not known:
            return {"status": "tickets_not_found", "factory_id": fid, "issues": wanted}
        cur = await db.execute(
            """
            SELECT intake_id FROM codaf.intake
            WHERE factory_id = %s AND source = %s AND body = %s AND state = 'queued'
            ORDER BY intake_id ASC
            LIMIT 1
            """,
            (fid, DISPATCH_SOURCE, body),
        )
        row = await cur.fetchone()
        if row is None:
            cur = await db.execute(
                "SELECT count(*) FROM codaf.intake WHERE source = %s AND state = 'queued'",
                (DISPATCH_SOURCE,),
            )
            pending = await cur.fetchone()
            if pending is not None and int(pending[0]) >= MAX_PENDING_PROPOSALS:
                # The Attention Queue lists this many; one more would be hidden from the owner
                return {
                    "status": "too_many_pending_proposals",
                    "pending": int(pending[0]),
                    "note": "Ask the owner to approve or dismiss pending proposals first.",
                }
        intake_id = (
            int(row[0])
            if row is not None
            else await IntakeRepo(db).enqueue(
                team_id=str(factory["team_id"]),
                launched_by=owner_user,
                factory_id=fid,
                source=DISPATCH_SOURCE,
                body=body,
            )
        )
    return {
        "status": "pending_owner_approval",
        "intake_id": intake_id,
        "factory_id": fid,
        "tickets": [
            {
                "issue": n,
                "approval": "approved" if known[n] else "needs_owner_approval",
            }
            for n in wanted
            if n in known
        ],
        "unknown_issues": [n for n in wanted if n not in known],
        "note": (
            "Pending launch request recorded. Nothing has been approved or launched: the owner "
            "approves or dismisses it as a Proposed run in the Attention Queue, and every "
            "approved ticket still waits for the 6-check Gate."
        ),
    }


async def run_status(conn: DbTarget, *, run_id: str) -> dict[str, Any]:
    """Read-only status of one run (the Path A ``run_status`` fields plus attempt)."""
    async with acquire_connection(conn) as db:
        cur = await db.execute(
            """
            SELECT run_id, factory_id, issue_number, attempt, state, exit_code, pr_url
            FROM codaf.runs
            WHERE run_id = %s
            """,
            ((run_id or "").strip(),),
        )
        r = await cur.fetchone()
    if r is None:
        return {"error": f"Run {run_id!r} not found"}
    return {
        "run_id": r[0],
        "factory_id": r[1],
        "issue_number": int(r[2]),
        "attempt": int(r[3]),
        "state": r[4],
        "exit_code": r[5],
        "pr_url": r[6],
    }


async def read_evidence(conn: DbTarget, *, run_id: str) -> dict[str, Any]:
    """A run's evidence pack summary (#187): ``load_evidence_summary``, never the file bytes.

    Reads only the worker-recorded Lakebase rows (never the agent-writable run folder).
    """
    rid = (run_id or "").strip()
    async with acquire_connection(conn) as db:
        summary = await load_evidence_summary(db, rid)
    if summary is None:
        return {"status": "not_found", "run_id": rid, "reason": "No evidence pack for this run."}
    return {"run_id": rid, **summary}


def build_skills_tools(
    conn: DbTarget,
    *,
    owner_user: str,
    token: str,
    workspace_host: str,
    transport: httpx.AsyncBaseTransport | None = None,
    secrets: tuple[str, ...] = (),
) -> list[FunctionTool]:
    """#187: ``list_skills`` / ``load_skill`` / ``read_skill_files`` over the Skills MCP.

    Read-only and pinned to the owner's UC skills schema (``codaf.skills.mcp``).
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
        _json_tool(
            "list_skills",
            "List the skills in the owner's PartyFact skills schema (name and description).",
            {},
            [],
            _tool("list_skills"),
            secrets,
        ),
        _json_tool(
            "load_skill",
            "Load one skill's SKILL.md. Use it when a skill's description matches the task.",
            name_prop,
            ["name"],
            _tool("load_skill"),
            secrets,
        ),
        _json_tool(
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


def build_new_tools(
    conn: DbTarget, *, owner_user: str, secrets: tuple[str, ...] = ()
) -> list[FunctionTool]:
    async def _dispatch(args: dict[str, Any]) -> dict[str, Any]:
        return await dispatch_run(
            conn,
            owner_user=owner_user,
            factory_id=str(args.get("factory_id") or ""),
            issues=args.get("issues"),  # type-checked in dispatch_run, never coerced
        )

    async def _status(args: dict[str, Any]) -> dict[str, Any]:
        return await run_status(conn, run_id=str(args.get("run_id") or ""))

    async def _evidence(args: dict[str, Any]) -> dict[str, Any]:
        return await read_evidence(conn, run_id=str(args.get("run_id") or ""))

    run_id_prop = {"run_id": {"type": "string", "description": "Exact CoDAF run id (run_...)."}}
    return [
        _json_tool(
            "dispatch_run",
            "Record a PENDING launch request for existing GitHub tickets. It never approves, "
            "launches, or changes Gate inputs: the owner still approves each ticket (Approve & "
            "Launch in the Attention Queue) before the 6-check Gate runs.",
            {
                "factory_id": {"type": "string", "description": "Factory id of the tickets."},
                "issues": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "GitHub issue numbers already synced into the factory.",
                },
            },
            ["factory_id", "issues"],
            _dispatch,
            secrets,
        ),
        _json_tool(
            "run_status",
            "Read the current state, exit code and PR URL of one CoDAF run.",
            run_id_prop,
            ["run_id"],
            _status,
            secrets,
        ),
        _json_tool(
            "read_evidence",
            "Read a run's evidence pack summary: validate_pwaf result, URL scan, User-Agent proof, "
            "build report and file list (no file contents). not_found when the run has none.",
            run_id_prop,
            ["run_id"],
            _evidence,
            secrets,
        ),
    ]
