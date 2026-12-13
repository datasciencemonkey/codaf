"""Genie One MCP client: read-only allowlist & hash-bound fresh-OBO write approvals."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from typing import Any

import httpx

from codaf.db.pool import DbTarget, acquire_connection
from codaf.protocols import CredentialBroker

_MCP_SERVICE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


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
    ) -> None:
        self._conn = conn
        self._base = workspace_host.rstrip("/")
        self._broker = broker
        self._read_allowlist = set(DEFAULT_READ_ONLY_TOOLS) | set(extra_read_only_tools or set())
        self._transport = transport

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
            async with acquire_connection(self._conn) as db:
                await db.execute(
                    """
                    INSERT INTO codaf.mcp_write_approvals
                      (approval_id, team_id, launched_by, factory_id, tool_name,
                       args_json, args_sha256, status)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, 'pending')
                    """,
                    (
                        approval_id,
                        team_id,
                        owner_user,
                        factory_id,
                        tool_name,
                        json.dumps(arguments, sort_keys=True),
                        args_sha,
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

        # Atomic single-statement claim ('pending' -> 'approved') prevents concurrent
        # double-execution of side-effecting MCP tools.
        async with acquire_connection(self._conn) as db:
            claim_cur = await db.execute(
                """
                UPDATE codaf.mcp_write_approvals
                SET status = 'approved', approved_by = %s, approved_at = NOW()
                WHERE approval_id = %s
                  AND status = 'pending'
                  AND args_sha256 = %s
                RETURNING tool_name, args_json, args_sha256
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
        async with acquire_connection(self._conn) as db:
            await db.execute(
                """
                UPDATE codaf.mcp_write_approvals
                SET status = 'executed', approved_by = %s, approved_at = NOW()
                WHERE approval_id = %s
                """,
                (approver, approval_id),
            )
        return {"status": "executed", "approval_id": approval_id, "result": result}

    async def _call_mcp(
        self,
        mcp_service: str,
        tool_name: str,
        arguments: dict[str, Any],
        token: str,
    ) -> Any:
        service = _validate_mcp_service(mcp_service)
        url = f"{self._base}/ai-gateway/mcp-services/{service}"
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json={"tool": tool_name, "arguments": arguments},
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"MCP call failed ({resp.status_code}): {resp.text}")
        data = resp.json()
        return data.get("result", data)
