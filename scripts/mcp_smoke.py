"""Smoke-check PartyFact's MCP server (#344) as the owner: list runs, then propose one run.

Point it at the deployed app after a deploy (it never deploys or changes the app):

    uv run --no-sync python scripts/mcp_smoke.py --app <app-name> --repo <owner/name>
    uv run --no-sync python scripts/mcp_smoke.py --url https://<app-url> --list-only

It signs in with the Databricks SDK's OAuth for ``--profile`` (default ``9cefok``; a PAT profile
is refused) and calls ``POST <app>/mcp`` directly, as Claude Code does: ``initialize``,
``notifications/initialized``, ``tools/list`` and ``list_runs``. Unless ``--list-only``, it then
calls ``start_run`` once, which records one **pending proposal** (dismiss it in PartyFact's Needs
you; nothing starts), and finds it with ``list_needs_you``. It also checks two refusals that
change nothing: a foreign ``Origin`` gets 403, and an ``approve_proposal`` tool call is refused.

``--local`` talks to a local dev-mode server (``http://127.0.0.1:<port>``) with no token.

The token goes only into this process's request headers: it is never printed, logged or
written, redirects are not followed (the Apps proxy answers a bad or expired token with a
redirect to its login page), and any JWT-shaped text in an error is redacted. Exit 0 when every
step passed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

PROTOCOL = "2025-06-18"
DEFAULT_INTENT = "MCP smoke check (#344): a proposal only; dismiss it in Needs you"
JWT_SHAPE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
APPS_DOMAIN = ".databricksapps.com"  # the only hosts that ever get the owner's token


def redact(text: str) -> str:
    return JWT_SHAPE.sub("<redacted-jwt>", text)


class SmokeError(RuntimeError):
    pass


class McpClient:
    """A minimal stateless streamable-HTTP JSON client for one ``/mcp`` endpoint."""

    def __init__(self, url: str, auth: Callable[[], dict[str, str]],
                 transport: httpx.BaseTransport | None = None) -> None:
        self.url = url.rstrip("/") + "/mcp"
        self.auth = auth
        self.http = httpx.Client(timeout=90.0, follow_redirects=False, transport=transport)
        self._next_id = 0

    def post(self, body: Any, **headers: str) -> httpx.Response:
        sent = {
            **self.auth(),  # fresh each call; never printed
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL,
            **headers,
        }
        resp = self.http.post(self.url, content=json.dumps(body).encode(), headers=sent)
        if resp.is_redirect or resp.status_code == 401:
            raise SmokeError(
                f"HTTP {resp.status_code} from the Apps proxy: it did not accept the token"
                " (sign in again: databricks auth login --profile <p>)"
            )
        return resp

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            body["params"] = params
        resp = self.post(body)
        if resp.status_code != 200:
            raise SmokeError(f"{method}: HTTP {resp.status_code}: {redact(resp.text[:300])}")
        return resp.json()  # type: ignore[no-any-return]

    def tool(self, name: str, **arguments: Any) -> tuple[bool, dict[str, Any]]:
        reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if "error" in reply:
            raise SmokeError(f"{name}: {redact(json.dumps(reply['error']))[:300]}")
        result = reply["result"]
        return bool(result.get("isError")), result.get("structuredContent") or {}


def sdk_auth(profile: str, app: str | None) -> tuple[Callable[[], dict[str, str]], str | None]:
    """OAuth headers for ``profile`` (a PAT profile is refused), and the app's URL if named."""
    from databricks.sdk import WorkspaceClient

    os.environ.pop("DATABRICKS_WORKSPACE_ID", None)  # an Isaac session's, for another workspace
    w = WorkspaceClient(profile=profile)
    if (w.config.auth_type or "").lower() == "pat":
        raise SmokeError(f"profile {profile!r} uses a PAT; use an OAuth (U2M) profile")

    def auth() -> dict[str, str]:
        headers = dict(w.config.authenticate())
        if not headers.get("Authorization", "").startswith("Bearer "):
            raise SmokeError("the SDK gave no bearer token for this profile")
        return {"Authorization": headers["Authorization"]}

    url = None
    if app:
        url = w.apps.get(app).url
        if not url:
            raise SmokeError(f"app {app!r} has no URL yet (is it deployed and running?)")
    return auth, url


def _apps_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").endswith(APPS_DOMAIN)


def _check(ok: bool, label: str, detail: str = "") -> None:
    print(f"[{'ok' if ok else 'FAIL'}] {label}{(': ' + detail) if detail else ''}")
    if not ok:
        raise SmokeError(label)


def run(client: McpClient, *, repo: str | None, intent: str, list_only: bool) -> None:
    init = client.rpc("initialize", {
        "protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "partyfact-mcp-smoke", "version": "1"},
    })
    info = init.get("result") or {}
    _check(info.get("serverInfo", {}).get("name") == "partyfact", "initialize",
           f"protocol {info.get('protocolVersion')}")
    note = client.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    _check(note.status_code == 202, "notifications/initialized", f"HTTP {note.status_code}")
    tools = sorted(t["name"] for t in client.rpc("tools/list")["result"]["tools"])
    _check(bool(tools), "tools/list", ", ".join(tools))

    failed, runs = client.tool("list_runs")
    _check(not failed, "list_runs", f"{len(runs.get('runs', []))} runs")
    for r in runs.get("runs", [])[:10]:
        print(f"     {r['run_id']}  {r['repo']}  {r['state']}")

    foreign = client.post({"jsonrpc": "2.0", "id": 0, "method": "ping"},
                          Origin="https://evil.example")
    _check(foreign.status_code == 403, "a foreign Origin is refused", f"HTTP {foreign.status_code}")
    refused = client.rpc("tools/call", {"name": "approve_proposal", "arguments": {}})
    _check("error" in refused, "approve_proposal is not a tool",
           str((refused.get("error") or {}).get("code")))
    if list_only:
        return

    assert repo is not None
    failed, proposed = client.tool("start_run", repo=repo, intent=intent)
    _check(not failed and proposed.get("status") == "pending_owner_approval", "start_run",
           redact(json.dumps({k: proposed.get(k) for k in ("status", "approval_id", "repo")})))
    failed, needs = client.tool("list_needs_you")
    ids = {item["approval_id"] for item in needs.get("items", [])}
    _check(not failed and proposed["approval_id"] in ids, "the proposal is in Needs you",
           f"{proposed['approval_id']} (dismiss it in PartyFact)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--app", help="the Databricks App name (its URL is looked up)")
    where.add_argument("--url", help="the app's URL, https://<app-url>")
    parser.add_argument("--profile", default="9cefok", help="Databricks CLI OAuth profile")
    parser.add_argument("--repo", help="public GitHub repo for start_run, owner/name")
    parser.add_argument("--intent", default=DEFAULT_INTENT, help="start_run intent (one line)")
    parser.add_argument("--list-only", action="store_true", help="read and refusals only")
    parser.add_argument("--local", action="store_true",
                        help="a local dev-mode server: no token (needs --url on localhost)")
    args = parser.parse_args(argv)
    if not args.list_only and not args.repo:
        parser.error("--repo is required unless --list-only")
    try:
        if args.local:
            if not args.url or urlsplit(args.url).hostname not in _LOCAL_HOSTS:
                raise SmokeError("--local needs --url on 127.0.0.1 or localhost")
            auth: Callable[[], dict[str, str]] = dict
            url = args.url
        else:
            if args.url and not _apps_url(args.url):
                raise SmokeError(f"--url must be https://<app>{APPS_DOMAIN}")
            auth, found = sdk_auth(args.profile, args.app)
            url = found or args.url
            if not _apps_url(url):
                raise SmokeError(f"the app URL is not https://<app>{APPS_DOMAIN}")
        run(McpClient(url, auth), repo=args.repo, intent=args.intent, list_only=args.list_only)
    except (SmokeError, httpx.HTTPError) as exc:
        print(f"FAILED: {redact(str(exc))}", file=sys.stderr)
        return 1
    print("MCP smoke check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
