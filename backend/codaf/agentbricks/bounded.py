"""The main agent's bounded read and drafting tools (moved out of the retired orchestrator, #257).

``list_factories``, ``list_sandboxes``, ``query_runs``, ``get_run``, ``invoke_mcp_tool``,
``draft_tickets`` and ``render_surface`` (PartyFact spec §5.1). Their names, descriptions and JSON
schemas are the ones the orchestrator's ``@beta_async_tool`` closures exposed, so the model sees
the same tools. None of them writes outside PartyFact's own tables: ``invoke_mcp_tool`` runs only
allowlisted reads and queues writes for owner approval, ``draft_tickets`` drafts and never files,
and ``render_surface`` builds A2UI through the engine (AGENTS.md invariant 8).

Every result is capped at ``MAX_TOOL_RESULT_BYTES`` and redacted of the turn's tokens, because an
upstream error can echo a bearer and tool output is stored in the session.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from agents import FunctionTool, RunContextWrapper

from codaf.a2ui.engine import ALLOWED_COMPONENTS, A2UIEngine, A2UIValidationError
from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import FactoryRepo
from codaf.genie.client import GenieOneClient
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.protocols import CredentialBroker

MAX_TOOL_RESULT_BYTES = 8192
TRUNCATION_MARKER = "\n...[TRUNCATED]"
REDACTED = "[REDACTED]"


def cap_tool_result(raw: str, *, max_bytes: int = MAX_TOOL_RESULT_BYTES) -> str:
    """Cap tool result UTF-8 payload to max_bytes with an explicit truncation marker (#73)."""
    encoded = raw.encode("utf-8")
    if len(encoded) <= max_bytes:
        return raw
    marker_bytes = TRUNCATION_MARKER.encode("utf-8")
    budget = max(0, max_bytes - len(marker_bytes))
    trimmed = encoded[:budget].decode("utf-8", errors="ignore")
    return trimmed + TRUNCATION_MARKER


def redact(text: str, secrets: tuple[str, ...]) -> str:
    """Remove the turn's credentials from anything handed back to the model (and so stored)."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return text


def _str_prop(description: str, title: str, default: str | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"description": description, "title": title, "type": "string"}
    if default is not None:
        prop = {"default": default, **prop}
    return prop


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "additionalProperties": False,
        "properties": properties,
        "type": "object",
    }
    if required:
        schema["required"] = required
    return schema


def _tool(
    name: str,
    description: str,
    schema: dict[str, Any],
    fn: Callable[[dict[str, Any]], Awaitable[str]],
    secrets: tuple[str, ...],
) -> FunctionTool:
    async def _invoke(_ctx: RunContextWrapper[Any], raw_args: str) -> str:
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError as exc:
            return json.dumps({"error": f"Invalid tool arguments: {exc.msg}"})
        if not isinstance(args, dict):
            return json.dumps({"error": "Tool arguments must be a JSON object"})
        try:
            return redact(await fn(args), secrets)
        except Exception as exc:  # errors go back to the model, as they always did
            return redact(json.dumps({"error": str(exc)}), secrets)

    return FunctionTool(
        name=name,
        description=description,
        params_json_schema=schema,
        on_invoke_tool=_invoke,
        strict_json_schema=False,
    )


def build_bounded_tools(
    conn: DbTarget,
    *,
    a2ui: A2UIEngine,
    drafter: TicketDrafter,
    genie: GenieOneClient | None,
    broker: CredentialBroker | None,
    workspace_host: str,
    owner_user: str,
    team_id: str,
    mode: str,
    factory_id: str | None,
    obo_token: str | None,
    emitted: list[dict[str, Any]],
    drafted: dict[str, Any],
    secrets: tuple[str, ...] = (),
) -> list[FunctionTool]:
    """The seven tools for one turn. ``emitted`` collects ``render_surface`` cards;
    ``drafted["batch"]`` holds the latest ``draft_tickets`` outcome (``{factory_id, drafts}``, or
    None after a failed call), so the hand-off only reflects a plan that validated."""
    repairs = {"count": 0}

    async def list_factories(_args: dict[str, Any]) -> str:
        async with acquire_connection(conn) as db:
            items = await FactoryRepo(db).list_factories(owner=owner_user)
        trimmed = [
            {
                "factory_id": item.get("factory_id"),
                "name": item.get("name"),
                "repo": (item.get("config") or {}).get("repo"),
                "default_branch": (item.get("config") or {}).get("default_branch"),
                "execution_target": (item.get("config") or {}).get("execution_target"),
                "engine": (item.get("config") or {}).get("engine"),
                "allowed_paths": (item.get("config") or {}).get("allowed_paths"),
                "intent": str((item.get("config") or {}).get("intent") or "")[:200],
            }
            for item in items
        ]
        return cap_tool_result(json.dumps(trimmed, default=str))

    async def query_runs(args: dict[str, Any]) -> str:
        capped = max(1, min(int(args.get("limit", 10)), 25))
        async with acquire_connection(conn) as db:
            cur = await db.execute(
                """
                SELECT run_id, factory_id, issue_number, target, state,
                       exit_code, pr_url, summary
                FROM codaf.runs
                ORDER BY started_at DESC
                LIMIT %s
                """,
                (capped,),
            )
            rows = [
                {
                    "run_id": r[0],
                    "factory_id": r[1],
                    "issue_number": int(r[2]),
                    "target": r[3],
                    "state": r[4],
                    "exit_code": r[5],
                    "pr_url": r[6],
                    "summary": str(r[7] or "")[:300],
                }
                for r in await cur.fetchall()
            ]
        return cap_tool_result(json.dumps(rows))

    async def get_run(args: dict[str, Any]) -> str:
        run_id = str(args["run_id"]).strip()
        async with acquire_connection(conn) as db:
            cur = await db.execute(
                """
                SELECT run_id, factory_id, issue_number, attempt, parent_run_id, target,
                       state, exit_code, pr_url, usd_spent, summary, bundle_check, report_json
                FROM codaf.runs
                WHERE run_id = %s
                """,
                (run_id,),
            )
            r = await cur.fetchone()
        if r is None:
            return json.dumps({"error": f"Run {run_id!r} not found"})
        return cap_tool_result(
            json.dumps(
                {
                    "run_id": r[0],
                    "factory_id": r[1],
                    "issue_number": int(r[2]),
                    "attempt": int(r[3]),
                    "parent_run_id": r[4],
                    "target": r[5],
                    "state": r[6],
                    "exit_code": r[7],
                    "pr_url": r[8],
                    "usd_spent": float(r[9] or 0.0),
                    "summary": str(r[10] or "")[:1000],
                    "bundle_check": r[11],
                    "report_json": r[12],
                },
                default=str,
            )
        )

    async def invoke_mcp_tool(args: dict[str, Any]) -> str:
        if genie is None:
            return json.dumps({"status": "unavailable", "reason": "GenieOneClient not wired"})
        try:
            arguments = json.loads(str(args.get("arguments_json") or "{}"))
            if not isinstance(arguments, dict):
                return json.dumps({"error": "arguments_json must be a JSON object"})
        except json.JSONDecodeError as exc:
            return json.dumps({"error": f"Invalid arguments_json: {exc}"})
        res = await genie.invoke_tool(
            tool_name=str(args["tool_name"]),
            arguments=arguments,
            team_id=team_id,
            owner_user=owner_user,
            factory_id=factory_id,
            obo_token=obo_token,
            mcp_service=str(args.get("mcp_service") or "system.ai.genie_one_mcp"),
        )
        return cap_tool_result(json.dumps(res, default=str))

    async def draft_tickets(args: dict[str, Any]) -> str:
        drafted["batch"] = None
        fid = (str(args.get("target_factory_id") or "") or factory_id or "").strip()
        if not fid:
            return json.dumps({"error": "factory_id is required to draft grounded tickets"})
        try:
            drafts = await drafter.draft(
                owner_user=owner_user,
                factory_id=fid,
                user_request=str(args["request"]),
                obo_token=obo_token,
            )
        except ValueError as exc:
            return json.dumps({"error": str(exc)})
        drafted["batch"] = {"factory_id": fid, "drafts": drafts}
        return cap_tool_result(json.dumps({"factory_id": fid, "drafts": drafts}))

    async def render_surface(args: dict[str, Any]) -> str:
        data_model_json = str(args.get("data_model_json") or "")
        try:
            blocks = json.loads(str(args["blocks_json"]))
            if not isinstance(blocks, list):
                raise A2UIValidationError("blocks_json must be a JSON array")
            data_model = json.loads(data_model_json) if data_model_json.strip() else None
            if data_model is not None and not isinstance(data_model, dict):
                raise A2UIValidationError("data_model_json must be a JSON object")
            env = a2ui.create_structured_surface(
                title=str(args["title"]), mode=mode, blocks=blocks, data_model=data_model
            )
        except (json.JSONDecodeError, A2UIValidationError) as exc:
            repairs["count"] += 1
            return json.dumps(
                {
                    "error": str(exc),
                    "repair_attempt": repairs["count"],
                    "max_repairs": 2,
                    "allowed_components": sorted(ALLOWED_COMPONENTS),
                }
            )
        emitted.append(env)
        return json.dumps({"surface_id": env["surface_id"], "envelope_seq": env["envelope_seq"]})

    async def list_sandboxes(_args: dict[str, Any]) -> str:
        from codaf.execution.sandbox_sdk import SdkSandboxClient
        from codaf.interfaces.credentials import BrokerCredentialProvider

        wired = {"sandbox_target_wired": True, "workspace_host": workspace_host}
        if broker is None:
            return json.dumps(
                {
                    **wired,
                    "sandboxes": [],
                    "note": (
                        "Databricks SandboxTarget is wired into CoDAF's Factory Worker. "
                        "Approved tickets run automatically in isolated Databricks Sandboxes."
                    ),
                }
            )
        try:
            auth_st = await broker.auth_state()
            if auth_st in {"UNAUTHENTICATED", "PAUSED_AUTH", "INTERACTIVE_OBO_ONLY"}:
                return json.dumps(
                    {
                        **wired,
                        "auth_state": auth_st,
                        "sandboxes": [],
                        "note": (
                            "Databricks SandboxTarget is configured on this workspace. "
                            "Ask for a run in chat and approve it to dispatch it into an "
                            "isolated Databricks Sandbox."
                        ),
                    }
                )
            client = SdkSandboxClient(
                workspace_host=workspace_host,
                credential_provider=BrokerCredentialProvider(broker),
            )
            items = [
                {"sandbox_id": s.sandbox_id, "name": s.name, "state": s.state.value}
                for s in await client.list_sandboxes(name_prefix="pf-")
            ]
            return cap_tool_result(json.dumps({**wired, "sandboxes": items[:20]}))
        except Exception as exc:
            return json.dumps(
                {
                    **wired,
                    "sandboxes": [],
                    "note": f"Sandbox list check unavailable right now ({type(exc).__name__}).",
                }
            )

    no_args = _schema({})
    return [
        _tool(
            "list_factories",
            "List trimmed summaries of CoDAF factories owned by the current developer.",
            no_args,
            list_factories,
            secrets,
        ),
        _tool(
            "list_sandboxes",
            "Check read-only Databricks Sandbox readiness & list PartyFact (pf-*) sandboxes.",
            no_args,
            list_sandboxes,
            secrets,
        ),
        _tool(
            "query_runs",
            "List recent CoDAF runs across factories with status, exit_code & summary.",
            _schema(
                {
                    "limit": {
                        "default": 10,
                        "description": "Maximum number of recent runs to return (1 to 25).",
                        "title": "Limit",
                        "type": "integer",
                    }
                }
            ),
            query_runs,
            secrets,
        ),
        _tool(
            "get_run",
            "Inspect detailed status, failure summary, bundle_check & report_json for one run.",
            _schema(
                {"run_id": _str_prop("Exact CoDAF run identifier (e.g. `run_...`).", "Run Id")},
                ["run_id"],
            ),
            get_run,
            secrets,
        ),
        _tool(
            "invoke_mcp_tool",
            "Invoke a Unity Gateway MCP tool under CoDAF's read-allowlist / write-approval "
            "policy.\n\nRead-only allowlisted tools run immediately; side-effecting write tools "
            "are queued\nin codaf.mcp_write_approvals for the owner's confirmation.",
            _schema(
                {
                    "tool_name": _str_prop("Exact MCP tool name.", "Tool Name"),
                    "arguments_json": _str_prop(
                        "JSON object string of tool arguments.", "Arguments Json", "{}"
                    ),
                    "mcp_service": _str_prop(
                        "Unity Gateway MCP service identifier.",
                        "Mcp Service",
                        "system.ai.genie_one_mcp",
                    ),
                },
                ["tool_name"],
            ),
            invoke_mcp_tool,
            secrets,
        ),
        _tool(
            "draft_tickets",
            "Draft grounded, path-validated GitHub tickets without writing to GitHub.",
            _schema(
                {
                    "request": _str_prop(
                        "Feature or bug description to decompose into structured tickets.",
                        "Request",
                    ),
                    "target_factory_id": _str_prop(
                        "Factory ID whose allowed_paths and open tickets ground the draft.",
                        "Target Factory Id",
                        "",
                    ),
                },
                ["request"],
            ),
            draft_tickets,
            secrets,
        ),
        _tool(
            "render_surface",
            "Render a schema-validated custom-catalog A2UI v1.0 surface to the Control Plane."
            "\n\nSupports all 18 catalog components (Table, Metric, CodeBlock, DiffPreview, "
            "Progress,\nAlert, Markdown, Badge, Form, Input, Select, CheckBox, Button, Row, "
            "Column, Card,\nText, Container) plus optional RFC 6901 `@path` bindings against "
            "data_model_json.",
            _schema(
                {
                    "title": _str_prop("Card heading displayed to the user.", "Title"),
                    "blocks_json": _str_prop(
                        "JSON array of `{component, props, children?}` objects.", "Blocks Json"
                    ),
                    "data_model_json": _str_prop(
                        'Optional JSON object bound via `{"@path": "/..."}` pointers.',
                        "Data Model Json",
                        "",
                    ),
                },
                ["title", "blocks_json"],
            ),
            render_surface,
            secrets,
        ),
    ]
