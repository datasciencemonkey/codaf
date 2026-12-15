"""Genie One MCP client: read-only allowlist & hash-bound fresh-OBO write approvals."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import uuid
from typing import Any

import httpx

from codaf.auth.cred_store import compute_row_hmac_ring, verify_row_hmac_ring
from codaf.db.pool import DbTarget, acquire_connection
from codaf.protocols import CredentialBroker

MCP_APPROVAL_HMAC_DOMAIN = "codaf.mcp_write_approvals.v1"

_MCP_SERVICE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
MCP_PROTOCOL_VERSION = "2025-03-26"


def _validate_mcp_service(mcp_service: str) -> str:
    cleaned = mcp_service.strip()
    if not cleaned or ".." in cleaned or not _MCP_SERVICE_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid mcp_service identifier: {mcp_service!r}")
    return cleaned

DEFAULT_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "genie_ask",
        "genie_poll_response",
        "genie_get_query_result",
        "genie_cancel_response",
        "view_ask",
    }
)


class GenieAuthRequiredError(PermissionError):
    """Raised when neither an OBO token nor an active CredentialBroker token is available."""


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
    ) -> dict[str, Any]:
        """Run Genie One workflow directly: genie_ask -> bounded poll -> genie_get_query_result."""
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
        mcp_service: str = "system.ai.genie_one_mcp",
    ) -> dict[str, Any]:
        """Execute allowlisted read-only tools immediately; queue all other tools for approval."""
        service = _validate_mcp_service(mcp_service)
        if tool_name not in self._read_allowlist:
            approval_id = f"mcp_{uuid.uuid4().hex[:14]}"
            args_sha = canonical_tool_hash(tool_name, arguments)
            row_hmac = (
                compute_row_hmac_ring(
                    self._active_hmac_key_id,
                    self._hmac_keys[self._active_hmac_key_id],
                    MCP_APPROVAL_HMAC_DOMAIN,
                    (approval_id, tool_name, args_sha, owner_user),
                )
                if self._hmac_keys is not None
                else None
            )
            async with acquire_connection(self._conn) as db:
                await db.execute(
                    """
                    INSERT INTO codaf.mcp_write_approvals
                      (approval_id, team_id, launched_by, factory_id, tool_name,
                       args_json, args_sha256, status, row_hmac)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, 'pending', %s)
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
                    ),
                )
            return {
                "status": "approval_required",
                "approval_id": approval_id,
                "tool_name": tool_name,
                "args_sha256": args_sha,
            }

        token = await self._resolve_token(obo_token)
        result = await self._call_mcp(service, tool_name, arguments, token)
        return {"status": "executed", "tool_name": tool_name, "result": result}

    async def approve_and_execute_write(
        self,
        *,
        approval_id: str,
        expected_args_sha256: str,
        approver: str,
        fresh_obo_token: str,
        mcp_service: str = "system.ai.genie_one_mcp",
    ) -> dict[str, Any]:
        """Atomically claim pending approval, verify SHA-256 binding, and execute with fresh OBO."""
        service = _validate_mcp_service(mcp_service)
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
                RETURNING tool_name, args_json, args_sha256, launched_by, row_hmac,
                          team_id, factory_id
                """,
                (approver, approval_id, expected_args_sha256),
            )
            claimed = await claim_cur.fetchone()
            if claimed is None:
                check_cur = await db.execute(
                    "SELECT status, args_sha256 FROM codaf.mcp_write_approvals "
                    "WHERE approval_id = %s",
                    (approval_id,),
                )
                existing = await check_cur.fetchone()
                if existing is None or existing[0] != "pending":
                    raise PermissionError(f"Pending MCP write approval {approval_id!r} not found")
                raise PermissionError("MCP write approval hash mismatch; execution refused")

            tool_name = str(claimed[0])
            args = dict(claimed[1] or {})
            stored_sha = str(claimed[2])
            launched_by = str(claimed[3])
            stored_hmac = str(claimed[4]) if claimed[4] is not None else None
            team_id = str(claimed[5])
            factory_id = str(claimed[6] or "global")
            if self._hmac_keys is not None:
                verify_row_hmac_ring(
                    self._hmac_keys,
                    MCP_APPROVAL_HMAC_DOMAIN,
                    (approval_id, tool_name, stored_sha, launched_by),
                    stored_hmac,
                )
        recomputed = canonical_tool_hash(tool_name, args)
        if not (
            hmac.compare_digest(stored_sha, expected_args_sha256)
            and hmac.compare_digest(recomputed, expected_args_sha256)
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
                    json.dumps({"approval_id": approval_id, "tool_name": tool_name}),
                ),
            )
        return {"status": "executed", "approval_id": approval_id, "result": result}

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
