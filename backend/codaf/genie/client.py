"""Genie One MCP client: read-only allowlist & hash-bound fresh-OBO write approvals."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from codaf.a2ui.engine import escape_markdown_html
from codaf.auth.cred_store import compute_row_hmac_ring, verify_row_hmac_ring
from codaf.db.pool import DbTarget, acquire_connection
from codaf.protocols import CredentialBroker

# v2 (#184) also binds the MCP service the write was queued for
MCP_APPROVAL_HMAC_DOMAIN = "codaf.mcp_write_approvals.v2"

# A name character first (".", "-x" would let httpx rewrite the URL path), at most 128 chars
_MCP_SERVICE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
MCP_PROTOCOL_VERSION = "2025-03-26"


def _validate_mcp_service(mcp_service: str) -> str:
    cleaned = mcp_service.strip()
    if not cleaned or ".." in cleaned or not _MCP_SERVICE_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid mcp_service identifier: {mcp_service!r}")
    return cleaned


def mcp_approval_hmac_fields(
    approval_id: str, tool_name: str, args_sha256: str, launched_by: str, mcp_service: str | None
) -> tuple[str, ...]:
    """The row-HMAC'd fields of a queued MCP write (a NULL service, pre-#184, signs as "")."""
    return (approval_id, tool_name, args_sha256, launched_by, mcp_service or "")


# The read allowlist applies to the Genie One MCP service only (#182 review): the same tool name on
# any other service is a write until the owner approves it. Cancelling a response changes state,
# so it is not on the list either.
GENIE_ONE_MCP_SERVICE = "system.ai.genie_one_mcp"
DEFAULT_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "genie_ask",
        "genie_poll_response",
        "genie_get_query_result",
        "view_ask",
    }
)


class GenieAuthRequiredError(PermissionError):
    """Raised when neither an OBO token nor an active CredentialBroker token is available."""


_MCP_HTTP_STATUS_RE = re.compile(r"MCP JSON-RPC [A-Za-z0-9_/.-]+ failed \((\d{3})\)")


def mcp_http_status(exc: BaseException) -> int | None:
    """The HTTP status of a failed MCP call (``_rpc`` raises ``RuntimeError`` for every one)."""
    match = _MCP_HTTP_STATUS_RE.search(str(exc))
    return int(match.group(1)) if match else None


def canonical_tool_hash(tool_name: str, arguments: dict[str, Any]) -> str:
    """Compute canonical SHA-256 over (tool_name, sorted-key arguments) for approval binding."""
    canonical = json.dumps(
        {"tool": tool_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def format_genie_response_markdown(res: dict[str, Any]) -> str:
    """Format a Genie One MCP ask_and_poll response into clean readable Markdown."""
    resp = res.get("response")
    parts: list[str] = []
    if isinstance(resp, dict):
        for key in ("final_answer", "answer", "text", "summary", "content", "message", "error"):
            val = resp.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
        items = resp.get("items") or resp.get("attachments")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                for sub_k in ("text", "content", "description", "answer"):
                    sv = item.get(sub_k)
                    if isinstance(sv, str) and sv.strip() and sv.strip() not in parts:
                        parts.append(sv.strip())
                sql_txt = item.get("sql") or item.get("query")
                if isinstance(sql_txt, str) and sql_txt.strip():
                    parts.append(f"```sql\n{sql_txt.strip()}\n```")
        deep_link = resp.get("deep_link")
        if isinstance(deep_link, str) and deep_link.startswith("https://"):
            parts.append(f"[Open full thread in Genie One]({deep_link})")
    elif isinstance(res.get("result"), str) and str(res["result"]).strip():
        parts.append(str(res["result"]).strip())

    qr = res.get("query_result")
    if isinstance(qr, dict) and qr:
        parts.append(f"```json\n{json.dumps(qr, indent=2, default=str)[:3000]}\n```")
    elif isinstance(qr, str) and qr.strip():
        parts.append(qr.strip())

    if not parts:
        raw_dump = json.dumps(resp or res, indent=2, default=str)[:3000]
        st = res.get("status", "unknown")
        return f"Genie One returned status `{st}`:\n\n```json\n{raw_dump}\n```"
    return "\n\n".join(parts)


def _extract_tabular_query_result(qr: Any) -> tuple[list[str], list[list[str]]] | None:
    """Extract (columns, rows) from Databricks SQL Statement / Genie query_result shapes."""
    if not qr:
        return None
    if isinstance(qr, list) and qr and all(isinstance(r, dict) for r in qr):
        cols = [str(k) for k in qr[0]]
        rows = [[str(r.get(c, "")) for c in cols] for r in qr[:100]]
        return cols, rows
    if not isinstance(qr, dict):
        return None

    # Unwrap optional nested statement_response envelope
    target = qr.get("statement_response") if isinstance(qr.get("statement_response"), dict) else qr
    manifest = target.get("manifest") if isinstance(target.get("manifest"), dict) else None
    result_obj = target.get("result") if isinstance(target.get("result"), dict) else None
    if manifest and result_obj:
        schema_cols = (manifest.get("schema") or {}).get("columns") or []
        cols = [
            str(c.get("name") if isinstance(c, dict) else c)
            for c in schema_cols
            if (isinstance(c, dict) and c.get("name")) or isinstance(c, str)
        ]
        raw_rows = result_obj.get("data_array") or result_obj.get("rows") or []
        if cols and isinstance(raw_rows, list):
            rows = [
                ["" if cell is None else str(cell) for cell in (r if isinstance(r, list) else [r])]
                for r in raw_rows[:100]
            ]
            return cols, rows

    raw_cols = target.get("columns")
    raw_rows = target.get("rows") if target.get("rows") is not None else target.get("data_array")
    if isinstance(raw_cols, list) and raw_cols and isinstance(raw_rows, list):
        cols = [
            str(c.get("name") if isinstance(c, dict) else c)
            for c in raw_cols
        ]
        rows = [
            ["" if cell is None else str(cell) for cell in (r if isinstance(r, list) else [r])]
            for r in raw_rows[:100]
        ]
        return cols, rows
    return None


def _answer_parts(resp: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    for key in ("final_answer", "answer", "text", "summary", "content", "message", "error"):
        val = resp.get(key)
        if isinstance(val, str) and val.strip() and val.strip() not in parts:
            parts.append(val.strip())
    return parts


def genie_answer_text(res: dict[str, Any]) -> str:
    """Genie One's written answer in an ``ask_and_poll`` payload, as plain text (Path A, #257)."""
    resp = res.get("response")
    if isinstance(resp, dict):
        return "\n\n".join(_answer_parts(resp))
    return str(res.get("result") or "").strip()


def build_genie_a2ui_blocks(res: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert a Genie One MCP ask_and_poll payload into rich custom-catalog A2UI blocks."""
    resp = res.get("response")
    narrative_parts: list[str] = []
    sql_queries: list[str] = []

    if isinstance(resp, dict):
        narrative_parts.extend(_answer_parts(resp))
        top_sql = resp.get("sql") or resp.get("query")
        if isinstance(top_sql, str) and top_sql.strip():
            sql_queries.append(top_sql.strip())

        items = resp.get("items") or resp.get("attachments")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                for sub_k in ("text", "content", "description", "answer"):
                    sv = item.get(sub_k)
                    if isinstance(sv, str) and sv.strip() and sv.strip() not in narrative_parts:
                        narrative_parts.append(sv.strip())
                sql_txt = item.get("sql") or item.get("query")
                if (
                    isinstance(sql_txt, str)
                    and sql_txt.strip()
                    and sql_txt.strip() not in sql_queries
                ):
                    sql_queries.append(sql_txt.strip())

        deep_link = resp.get("deep_link")
        if isinstance(deep_link, str) and deep_link.startswith("https://"):
            narrative_parts.append(f"[Open full thread in Genie One]({deep_link})")
    elif isinstance(res.get("result"), str) and str(res["result"]).strip():
        narrative_parts.append(str(res["result"]).strip())

    blocks: list[dict[str, Any]] = []
    if narrative_parts:
        md_text = escape_markdown_html("\n\n".join(narrative_parts))
        blocks.append({"id": "genie-md", "component": "Markdown", "props": {"text": md_text}})

    tabular = _extract_tabular_query_result(res.get("query_result"))
    if tabular is not None:
        cols, rows = tabular
        if len(rows) == 1 and 1 <= len(cols) <= 4:
            blocks.append(
                {
                    "id": "genie-kpi-row",
                    "component": "Row",
                    "children": [
                        {
                            "id": f"genie-kpi-{idx}",
                            "component": "Metric",
                            "props": {
                                "label": cols[idx],
                                "value": rows[0][idx] if idx < len(rows[0]) else "",
                            },
                        }
                        for idx in range(len(cols))
                    ],
                }
            )
        blocks.append(
            {
                "id": "genie-table",
                "component": "Table",
                "props": {"columns": cols, "rows": rows},
            }
        )
    elif res.get("query_result"):
        qr = res["query_result"]
        qr_text = (
            json.dumps(qr, indent=2, default=str)[:3000]
            if isinstance(qr, (dict, list))
            else str(qr)[:3000]
        )
        blocks.append(
            {
                "id": "genie-qr-code",
                "component": "CodeBlock",
                "props": {"language": "json", "code": qr_text},
            }
        )

    for idx, sql_txt in enumerate(sql_queries[:3]):
        blocks.append(
            {
                "id": f"genie-sql-{idx}",
                "component": "CodeBlock",
                "props": {"language": "sql", "code": sql_txt[:6000]},
            }
        )

    if not blocks:
        fallback_md = escape_markdown_html(format_genie_response_markdown(res))
        blocks.append(
            {"id": "genie-fallback", "component": "Markdown", "props": {"text": fallback_md}}
        )

    # Contextual follow-up chips (D8): prefer Genie's own suggested questions; only add
    # SQL/driver chips when tabular query results or SQL queries are actually present.
    followup_buttons: list[dict[str, Any]] = []
    suggested: list[str] = []
    if isinstance(resp, dict):
        raw_sug = resp.get("suggested_questions") or resp.get("follow_up_questions")
        if isinstance(raw_sug, list):
            for item in raw_sug[:3]:
                q = str(item.get("question") if isinstance(item, dict) else item or "").strip()
                if q:
                    suggested.append(q)

    if suggested:
        for i, q in enumerate(suggested):
            followup_buttons.append(
                {
                    "id": f"genie-fu-{i + 1}",
                    "component": "Button",
                    "props": {
                        "label": q[:80],
                        "onClick": {
                            "@call": "invoke_codaf_action",
                            "action": "run_genie_followup",
                            "payload": {"prompt": q, "mode": "ask_genie"},
                        },
                    },
                }
            )
    elif tabular is not None or bool(sql_queries):
        followup_buttons = [
            {
                "id": "genie-fu-1",
                "component": "Button",
                "props": {
                    "label": "Break down key drivers",
                    "onClick": {
                        "@call": "invoke_codaf_action",
                        "action": "run_genie_followup",
                        "payload": {
                            "prompt": "Break down the main drivers behind those results.",
                            "mode": "ask_genie",
                        },
                    },
                },
            },
            {
                "id": "genie-fu-2",
                "component": "Button",
                "props": {
                    "label": "Show sources & SQL",
                    "onClick": {
                        "@call": "invoke_codaf_action",
                        "action": "run_genie_followup",
                        "payload": {
                            "prompt": "Show the underlying sources, tables, or SQL used.",
                            "mode": "ask_genie",
                        },
                    },
                },
            },
        ]

    if followup_buttons:
        blocks.append({"id": "genie-followups", "component": "Row", "children": followup_buttons})
    return blocks


class GenieOneClient:
    """Calls Databricks Unity Gateway MCP services under strict read-only allowlist control."""

    def __init__(
        self,
        *,
        conn: DbTarget,
        workspace_host: str,
        broker: CredentialBroker | None = None,
        extra_read_only_tools: set[str] | None = None,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        hmac_key: bytes | None = None,
        hmac_keys: dict[str, bytes] | None = None,
        active_hmac_key_id: str = "v1",
    ) -> None:
        self._conn = conn
        self._base = workspace_host.rstrip("/")
        self._broker = broker
        self._read_allowlist = set(DEFAULT_READ_ONLY_TOOLS) | set(extra_read_only_tools or set())
        self._transport = transport
        if hmac_keys is not None:
            self._hmac_keys: dict[str, bytes] | None = dict(hmac_keys)
            self._active_hmac_key_id = active_hmac_key_id
        elif hmac_key is not None:
            self._hmac_keys = {active_hmac_key_id: hmac_key}
            self._active_hmac_key_id = active_hmac_key_id
        else:
            self._hmac_keys = None
            self._active_hmac_key_id = active_hmac_key_id
        self._sessions: dict[str, str] = {}

    async def _rpc(
        self,
        *,
        mcp_service: str,
        method: str,
        params: dict[str, Any],
        token: str,
    ) -> dict[str, Any]:
        service = _validate_mcp_service(mcp_service)
        url = f"{self._base}/ai-gateway/mcp-services/{service}"
        headers: dict[str, str] = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        session_id = self._sessions.get(service)
        if session_id:
            headers["Mcp-Session-Id"] = session_id

        rpc_body = {
            "jsonrpc": "2.0",
            "id": f"rpc_{uuid.uuid4().hex[:12]}",
            "method": method,
            "params": params,
        }
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            resp = await client.post(url, headers=headers, json=rpc_body)

        new_sid = resp.headers.get("mcp-session-id")
        if new_sid:
            self._sessions[service] = new_sid

        if resp.status_code >= 400:
            raise RuntimeError(f"MCP JSON-RPC {method} failed ({resp.status_code}): {resp.text}")

        data = resp.json()
        if isinstance(data, dict) and "error" in data and data["error"] is not None:
            err = data["error"]
            raise RuntimeError(f"MCP JSON-RPC {method} error: {err}")
        if isinstance(data, dict) and "result" in data:
            res = data["result"]
            return res if isinstance(res, dict) else {"value": res}
        return data if isinstance(data, dict) else {"value": data}

    async def discover_tools(
        self,
        *,
        mcp_service: str = "system.ai.genie_one_mcp",
        obo_token: str | None = None,
    ) -> list[dict[str, Any]]:
        """Initialize a streamable-HTTP MCP session and list tools tagged with read_only."""
        service = _validate_mcp_service(mcp_service)
        token = await self._resolve_token(obo_token)
        if service not in self._sessions:
            await self._rpc(
                mcp_service=service,
                method="initialize",
                params={
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "codaf", "version": "0.1.0"},
                },
                token=token,
            )
        listed = await self._rpc(
            mcp_service=service,
            method="tools/list",
            params={},
            token=token,
        )
        raw_tools = listed.get("tools") or []
        out: list[dict[str, Any]] = []
        for t in raw_tools:
            if not isinstance(t, dict) or not t.get("name"):
                continue
            name = str(t["name"])
            out.append(
                {
                    "name": name,
                    "description": str(t.get("description") or ""),
                    "inputSchema": dict(t.get("inputSchema") or {}),
                    "read_only": name in self._read_allowlist,
                    "mcp_service": service,
                }
            )
        return out

    async def ask_and_poll(
        self,
        *,
        question: str,
        team_id: str,
        owner_user: str,
        factory_id: str | None,
        obo_token: str | None = None,
        conversation_id: str | None = None,
        mcp_service: str = "system.ai.genie_one_mcp",
        max_polls: int = 12,
        poll_interval_seconds: float = 0.05,
        on_progress: Callable[[str], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Run Genie One workflow directly: genie_ask -> bounded poll -> genie_get_query_result."""
        if on_progress is not None:
            await on_progress("Submitting question to Genie One…")
        ask_args: dict[str, Any] = {"question": question}
        if conversation_id:
            ask_args["conversation_id"] = conversation_id
        ask_res = await self.invoke_tool(
            tool_name="genie_ask",
            arguments=ask_args,
            team_id=team_id,
            owner_user=owner_user,
            factory_id=factory_id,
            obo_token=obo_token,
            mcp_service=mcp_service,
        )
        payload = ask_res.get("result")
        if not isinstance(payload, dict):
            return {"status": "completed", "conversation_id": conversation_id, "result": payload}

        conv_id = str(payload.get("conversation_id") or conversation_id or "")
        # Live Genie One MCP uses `response_id` (legacy tests may return `message_id`)
        resp_id = payload.get("response_id")
        msg_id = payload.get("message_id")
        poll_id = resp_id or msg_id
        status = str(payload.get("status") or "COMPLETED").upper()

        poll_payload = payload
        if poll_id and status not in {"COMPLETED", "FAILED", "CANCELLED"}:
            poll_key = "response_id" if resp_id is not None else "message_id"
            for attempt in range(max_polls):
                if attempt > 0 and poll_interval_seconds > 0:
                    await asyncio.sleep(min(poll_interval_seconds * min(2**attempt, 8), 3.0))
                if on_progress is not None:
                    await on_progress("Genie One is analyzing workspace docs & data…")
                polled = await self.invoke_tool(
                    tool_name="genie_poll_response",
                    arguments={"conversation_id": conv_id, poll_key: str(poll_id)},
                    team_id=team_id,
                    owner_user=owner_user,
                    factory_id=factory_id,
                    obo_token=obo_token,
                    mcp_service=mcp_service,
                )
                if isinstance(polled.get("result"), dict):
                    poll_payload = polled["result"]
                    status = str(poll_payload.get("status") or "COMPLETED").upper()
                    if status in {"COMPLETED", "FAILED", "CANCELLED"}:
                        break

        query_result: Any = None
        item_id = poll_payload.get("item_id")
        att_id = poll_payload.get("attachment_id")
        if status == "COMPLETED" and poll_id and (item_id or att_id):
            if on_progress is not None:
                await on_progress("Fetching structured query results from Genie One…")
            qr_args: dict[str, Any] = {"conversation_id": conv_id}
            if resp_id is not None or item_id is not None:
                qr_args["response_id"] = str(poll_id)
                qr_args["item_id"] = str(item_id or att_id)
            else:
                qr_args["message_id"] = str(poll_id)
                qr_args["attachment_id"] = str(att_id)
            qr = await self.invoke_tool(
                tool_name="genie_get_query_result",
                arguments=qr_args,
                team_id=team_id,
                owner_user=owner_user,
                factory_id=factory_id,
                obo_token=obo_token,
                mcp_service=mcp_service,
            )
            query_result = qr.get("result")

        return {
            "status": status.lower(),
            "conversation_id": conv_id or None,
            "response_id": resp_id,
            "message_id": msg_id or resp_id,
            "response": poll_payload,
            "query_result": query_result,
        }

    async def _resolve_token(self, obo_token: str | None) -> str:
        tok = (obo_token or "").strip()
        if tok:
            return tok
        if self._broker is not None:
            state = await self._broker.auth_state()
            if state not in {"UNAUTHENTICATED", "INTERACTIVE_OBO_ONLY", "PAUSED_AUTH"}:
                return await self._broker.get_access_token()
        raise GenieAuthRequiredError(
            "auth_required: OBO user token or active CredentialBroker session required"
        )

    async def invoke_tool(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        team_id: str,
        owner_user: str,
        factory_id: str | None,
        obo_token: str | None = None,
        mcp_service: str = GENIE_ONE_MCP_SERVICE,
    ) -> dict[str, Any]:
        """Run allowlisted read-only Genie One tools now; queue every other call for approval."""
        service = _validate_mcp_service(mcp_service)
        if service != GENIE_ONE_MCP_SERVICE or tool_name not in self._read_allowlist:
            approval_id = f"mcp_{uuid.uuid4().hex[:14]}"
            args_sha = canonical_tool_hash(tool_name, arguments)
            row_hmac = (
                compute_row_hmac_ring(
                    self._active_hmac_key_id,
                    self._hmac_keys[self._active_hmac_key_id],
                    MCP_APPROVAL_HMAC_DOMAIN,
                    mcp_approval_hmac_fields(approval_id, tool_name, args_sha, owner_user, service),
                )
                if self._hmac_keys is not None
                else None
            )
            async with acquire_connection(self._conn) as db:
                await db.execute(
                    """
                    INSERT INTO codaf.mcp_write_approvals
                      (approval_id, team_id, launched_by, factory_id, tool_name,
                       args_json, args_sha256, status, row_hmac, mcp_service)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, 'pending', %s, %s)
                    """,
                    (
                        approval_id,
                        team_id,
                        owner_user,
                        factory_id,
                        tool_name,
                        json.dumps(arguments, sort_keys=True),
                        args_sha,
                        row_hmac,
                        service,
                    ),
                )
            return {
                "status": "approval_required",
                "approval_id": approval_id,
                "tool_name": tool_name,
                "args_sha256": args_sha,
                "mcp_service": service,
            }

        token = await self._resolve_token(obo_token)
        result = await self._call_mcp(service, tool_name, arguments, token)
        return {"status": "executed", "tool_name": tool_name, "result": result}

    async def approve_and_execute_write(
        self,
        *,
        approval_id: str,
        expected_args_sha256: str,
        expected_mcp_service: str,
        approver: str,
        fresh_obo_token: str,
    ) -> dict[str, Any]:
        """Claim a pending approval bound to (args hash, MCP service) and run it with fresh OBO.

        The write runs only on the service stored when it was queued, which must equal the one
        the owner approved (``expected_mcp_service``). There is no default service: a mismatch,
        or a row queued before #184 with no service, is refused and stays pending.
        """
        expected_service = _validate_mcp_service(expected_mcp_service)
        if not fresh_obo_token.strip():
            raise GenieAuthRequiredError("Fresh OBO token required to execute approved MCP write")

        # Atomic transactional claim ('pending' -> 'approved') + row HMAC verification
        # rolls back automatically if row HMAC fails (never leaves a tampered row approved).
        async with acquire_connection(self._conn) as db, db.transaction():
            claim_cur = await db.execute(
                """
                UPDATE codaf.mcp_write_approvals
                SET status = 'approved', approved_by = %s, approved_at = NOW()
                WHERE approval_id = %s
                  AND status = 'pending'
                  AND args_sha256 = %s
                  AND mcp_service = %s
                RETURNING tool_name, args_json, args_sha256, launched_by, row_hmac,
                          team_id, factory_id, mcp_service
                """,
                (approver, approval_id, expected_args_sha256, expected_service),
            )
            claimed = await claim_cur.fetchone()
            if claimed is None:
                check_cur = await db.execute(
                    "SELECT status, args_sha256, mcp_service FROM codaf.mcp_write_approvals "
                    "WHERE approval_id = %s",
                    (approval_id,),
                )
                existing = await check_cur.fetchone()
                if existing is None or existing[0] != "pending":
                    raise PermissionError(f"Pending MCP write approval {approval_id!r} not found")
                if existing[2] is None:
                    raise PermissionError(
                        "MCP write approval has no bound MCP service (queued before #184); "
                        "reject it and ask again"
                    )
                if existing[2] != expected_service:
                    raise PermissionError("MCP write approval service mismatch; execution refused")
                raise PermissionError("MCP write approval hash mismatch; execution refused")

            tool_name = str(claimed[0])
            args = dict(claimed[1] or {})
            stored_sha = str(claimed[2])
            launched_by = str(claimed[3])
            stored_hmac = str(claimed[4]) if claimed[4] is not None else None
            team_id = str(claimed[5])
            factory_id = str(claimed[6] or "global")
            service = _validate_mcp_service(str(claimed[7]))
            if self._hmac_keys is not None:
                verify_row_hmac_ring(
                    self._hmac_keys,
                    MCP_APPROVAL_HMAC_DOMAIN,
                    mcp_approval_hmac_fields(
                        approval_id, tool_name, stored_sha, launched_by, service
                    ),
                    stored_hmac,
                )
        recomputed = canonical_tool_hash(tool_name, args)
        if not (
            hmac.compare_digest(stored_sha, expected_args_sha256)
            and hmac.compare_digest(recomputed, expected_args_sha256)
            and hmac.compare_digest(service, expected_service)
        ):
            async with acquire_connection(self._conn) as db:
                await db.execute(
                    "UPDATE codaf.mcp_write_approvals SET status = 'rejected' "
                    "WHERE approval_id = %s",
                    (approval_id,),
                )
            raise PermissionError("MCP write approval hash mismatch; execution refused")

        result = await self._call_mcp(service, tool_name, args, fresh_obo_token.strip())
        async with acquire_connection(self._conn) as db, db.transaction():
            await db.execute(
                """
                UPDATE codaf.mcp_write_approvals
                SET status = 'executed', approved_by = %s, approved_at = NOW()
                WHERE approval_id = %s
                """,
                (approver, approval_id),
            )
            await db.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, source, type, data)
                VALUES (%s, %s, %s, 'human', 'mcp_write_executed', %s::jsonb)
                """,
                (
                    team_id,
                    approver,
                    factory_id,
                    json.dumps(
                        {
                            "approval_id": approval_id,
                            "tool_name": tool_name,
                            "mcp_service": service,
                        }
                    ),
                ),
            )
        return {
            "status": "executed",
            "approval_id": approval_id,
            "mcp_service": service,
            "result": result,
        }

    async def _call_mcp(
        self,
        mcp_service: str,
        tool_name: str,
        arguments: dict[str, Any],
        token: str,
    ) -> Any:
        result = await self._rpc(
            mcp_service=mcp_service,
            method="tools/call",
            params={"name": tool_name, "arguments": arguments},
            token=token,
        )
        # Unwrap standard MCP tools/call `content` blocks if present, preserving structured payload
        if isinstance(result, dict) and "structuredContent" in result:
            return result["structuredContent"]
        if isinstance(result, dict) and isinstance(result.get("content"), list):
            texts = [
                str(block.get("text"))
                for block in result["content"]
                if isinstance(block, dict) and block.get("type") == "text" and "text" in block
            ]
            if len(texts) == 1:
                try:
                    return json.loads(texts[0])
                except json.JSONDecodeError:
                    return texts[0]
            if texts:
                return "\n".join(texts)
        if isinstance(result, dict) and set(result.keys()) == {"value"}:
            return result["value"]
        return result
