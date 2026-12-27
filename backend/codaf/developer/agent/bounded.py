"""The developer app's bounded read and drafting tools (#257, from the retired orchestrator).

``list_factories``, ``list_sandboxes``, ``query_runs``, ``get_run``, ``invoke_mcp_tool`` and
``draft_tickets`` (PartyFact spec §5.1). Their names, descriptions and JSON schemas are the ones
the orchestrator's ``@beta_async_tool`` closures exposed, so the model sees the same tools. None of
them writes outside PartyFact's own tables: ``invoke_mcp_tool`` runs only allowlisted reads and
queues writes for owner approval, and ``draft_tickets`` drafts and never files. Results are capped
and redacted as in ``codaf.agentbricks.bounded``.
"""

from __future__ import annotations

import json
from typing import Any

from agents import FunctionTool

from codaf.agentbricks.bounded import cap_tool_result, object_schema, str_prop, text_tool
from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import FactoryRepo
from codaf.genie.client import GenieOneClient
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.protocols import CredentialBroker


def build_bounded_tools(
    conn: DbTarget,
    *,
    drafter: TicketDrafter,
    genie: GenieOneClient | None,
    broker: CredentialBroker | None,
    workspace_host: str,
    owner_user: str,
    team_id: str,
    factory_id: str | None,
    obo_token: str | None,
    drafted: dict[str, Any],
    secrets: tuple[str, ...] = (),
) -> list[FunctionTool]:
    """The six tools for one turn. ``drafted["batch"]`` holds the latest ``draft_tickets`` outcome
    (``{factory_id, drafts}``, or None after a failed call), so the hand-off only reflects a plan
    that validated."""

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

    no_args = object_schema({})
    return [
        text_tool(
            "list_factories",
            "List trimmed summaries of CoDAF factories owned by the current developer.",
            no_args,
            list_factories,
            secrets,
        ),
        text_tool(
            "list_sandboxes",
            "Check read-only Databricks Sandbox readiness & list PartyFact (pf-*) sandboxes.",
            no_args,
            list_sandboxes,
            secrets,
        ),
        text_tool(
            "query_runs",
            "List recent CoDAF runs across factories with status, exit_code & summary.",
            object_schema(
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
        text_tool(
            "get_run",
            "Inspect detailed status, failure summary, bundle_check & report_json for one run.",
            object_schema(
                {"run_id": str_prop("Exact CoDAF run identifier (e.g. `run_...`).", "Run Id")},
                ["run_id"],
            ),
            get_run,
            secrets,
        ),
        text_tool(
            "invoke_mcp_tool",
            "Invoke a Unity Gateway MCP tool under CoDAF's read-allowlist / write-approval "
            "policy.\n\nRead-only allowlisted tools run immediately; side-effecting write tools "
            "are queued\nin codaf.mcp_write_approvals for the owner's confirmation.",
            object_schema(
                {
                    "tool_name": str_prop("Exact MCP tool name.", "Tool Name"),
                    "arguments_json": str_prop(
                        "JSON object string of tool arguments.", "Arguments Json", "{}"
                    ),
                    "mcp_service": str_prop(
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
        text_tool(
            "draft_tickets",
            "Draft grounded, path-validated GitHub tickets without writing to GitHub.",
            object_schema(
                {
                    "request": str_prop(
                        "Feature or bug description to decompose into structured tickets.",
                        "Request",
                    ),
                    "target_factory_id": str_prop(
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
    ]
