"""Throwaway MCP server for the app-as-MCP spike (#337). Deployed as ``pf-spike-mcp-*`` only.

Serves stateless streamable-HTTP MCP at ``/mcp`` (JSON responses, no SSE, no sessions) with one
read-only tool, ``whoami``, which returns only the caller's user name: the ``sub`` of the
access token the Databricks Apps proxy forwards, once its signature verifies against the
workspace JWKS (``null`` otherwise). It never returns, logs or stores a token.

For the spike it also keeps, in memory, a redacted report of the last requests: header names,
the values of a few non-secret headers, cookie names (never values), and selected claims of the
forwarded access token after a JWKS signature check (never the token). ``GET /debug/requests``
returns that report; like every route it is reachable only through the Apps proxy.
"""

from __future__ import annotations

import base64
import collections
import itertools
import json
import os
import time
from typing import Any

import httpx
import jwt
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

app = FastAPI()

HOST = "https://" + os.environ.get("DATABRICKS_HOST", "").removeprefix("https://").rstrip("/")
SERVER_INFO = {"name": "pf-spike-mcp", "version": "0.1.0"}
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
OBSERVED: collections.deque[dict[str, Any]] = collections.deque(maxlen=40)
_SEQ = itertools.count(1)

# Values safe to keep verbatim (identity names, routing and protocol metadata, no credentials)
SAFE_VALUES = frozenset(
    {
        "x-forwarded-user",
        "x-forwarded-email",
        "x-forwarded-preferred-username",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-forwarded-for",
        "x-real-ip",
        "origin",
        "referer",
        "user-agent",
        "content-type",
        "accept",
        "mcp-protocol-version",
        "mcp-session-id",
        "sec-fetch-site",
        "sec-fetch-mode",
        "sec-fetch-dest",
        "x-request-id",
        "x-databricks-org-id",
        "host",
    }
)
TOKEN_CLAIMS = ("iss", "aud", "sub", "client_id", "azp", "scope", "scp", "typ", "jti")
_jwks: jwt.PyJWKClient | None = None


def _jwks_client() -> jwt.PyJWKClient:
    global _jwks
    if _jwks is None:
        meta = httpx.get(f"{HOST}/oidc/.well-known/oauth-authorization-server", timeout=10).json()
        _jwks = jwt.PyJWKClient(meta["jwks_uri"])
    return _jwks


def _claim_value(value: Any) -> Any:
    """A claim kept only if it is a short string, a number or a short list of strings."""
    if isinstance(value, bool | int | float):
        return value
    if isinstance(value, str) and len(value) <= 300:
        return value
    if isinstance(value, list) and all(isinstance(v, str) and len(v) <= 300 for v in value[:10]):
        return value[:10]
    return "<omitted>"


def _claims_report(token: str) -> dict[str, Any]:
    """Selected claims of a JWT plus whether its signature verifies; never the token itself."""
    if token.count(".") != 2:
        return {"jwt": False}
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except ValueError:
        return {"jwt": False}
    if not isinstance(claims, dict):
        return {"jwt": False}
    out: dict[str, Any] = {"jwt": True}
    out.update({k: _claim_value(claims[k]) for k in TOKEN_CLAIMS if k in claims})
    try:
        out["lifetime_s"] = int(claims["exp"]) - int(claims["iat"])
    except (KeyError, TypeError, ValueError):
        pass
    try:
        key = _jwks_client().get_signing_key_from_jwt(token)
        jwt.decode(token, key.key, algorithms=["RS256"], options={"verify_aud": False})
        out["signature_ok"] = True
    except Exception as exc:  # the report records any failure, by type only
        out["signature_ok"] = False
        out["signature_error"] = type(exc).__name__
    return out


def _header_report(request: Request) -> dict[str, Any]:
    names = sorted({k.lower() for k in request.headers.keys()})
    report: dict[str, Any] = {"header_names": names, "values": {}}
    for name in names:
        if name in SAFE_VALUES:
            report["values"][name] = request.headers.get(name)
    cookie = request.headers.get("cookie")
    if cookie is not None:
        # Names only, and only from name=value pairs: a bare part could be a value
        report["cookie_names"] = sorted(
            {
                part.split("=", 1)[0].strip() if "=" in part else "<nameless>"
                for part in cookie.split(";")
                if part.strip()
            }
        )
    forwarded = request.headers.get("x-forwarded-access-token")
    if forwarded:
        report["forwarded_token"] = _claims_report(forwarded)
    auth = request.headers.get("authorization")
    if auth:
        scheme, _, cred = auth.partition(" ")
        known = scheme.lower() in {"bearer", "basic"}
        report["authorization"] = {
            "scheme": scheme if known else "<other>",
            **(_claims_report(cred.strip()) if known else {}),
        }
    report["csrf_like_headers"] = [n for n in names if "csrf" in n or "xsrf" in n]
    return report


def _observe(request: Request, rpc_method: str | None) -> None:
    OBSERVED.append(
        {
            "seq": next(_SEQ),
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "http_method": request.method,
            "path": request.url.path,
            "rpc_method": rpc_method,
            **_header_report(request),
        }
    )


def _user(request: Request) -> str | None:
    """The caller's user name: the forwarded token's sub, only if its signature verifies."""
    forwarded = request.headers.get("x-forwarded-access-token")
    if forwarded:
        claims = _claims_report(forwarded)
        if claims.get("signature_ok") and isinstance(claims.get("sub"), str):
            return claims["sub"]
    return None


def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


WHOAMI = {
    "name": "whoami",
    "title": "Who am I",
    "description": "Returns the Databricks user name of the caller. Read-only.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "outputSchema": {
        "type": "object",
        "properties": {"user": {"type": ["string", "null"]}},
        "required": ["user"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}


def _handle(request: Request, msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:  # a notification (or a client response): nothing to answer
        return None
    if method == "initialize":
        asked = (msg.get("params") or {}).get("protocolVersion")
        version = asked if asked in PROTOCOLS else PROTOCOLS[1]
        return _result(
            msg_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": "Spike server. Call whoami to learn who you are signed in as.",
            },
        )
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": [WHOAMI]})
    if method == "tools/call":
        name = (msg.get("params") or {}).get("name")
        if name != "whoami":
            return _error(msg_id, -32602, f"Unknown tool: {name}")
        user = _user(request)
        return _result(
            msg_id,
            {
                "content": [{"type": "text", "text": user or "unknown"}],
                "structuredContent": {"user": user},
                "isError": False,
            },
        )
    return _error(msg_id, -32601, f"Method not found: {method}")


@app.post("/mcp")
async def mcp(request: Request) -> Response:
    try:
        body = await request.json()
    except ValueError:
        _observe(request, None)
        return JSONResponse(_error(None, -32700, "Parse error"), status_code=400)
    messages = body if isinstance(body, list) else [body]
    first = messages[0] if messages and isinstance(messages[0], dict) else {}
    _observe(request, first.get("method"))
    replies = [r for m in messages if isinstance(m, dict) for r in [_handle(request, m)] if r]
    if not replies:
        return Response(status_code=202)
    return JSONResponse(replies if isinstance(body, list) else replies[0])


@app.api_route("/mcp", methods=["GET", "DELETE"])
async def mcp_other(request: Request) -> Response:
    _observe(request, None)
    return Response(status_code=405, headers={"Allow": "POST"})


@app.get("/debug/requests")
async def debug_requests() -> JSONResponse:
    return JSONResponse(list(OBSERVED))


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def anything_else(request: Request, path: str) -> Response:
    # Records discovery probes (for example /.well-known/oauth-protected-resource)
    _observe(request, None)
    return JSONResponse({"detail": "not found"}, status_code=404)
