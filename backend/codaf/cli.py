"""Local Path A `codaf` CLI speaking exclusively over the pre-bound 0600 Unix domain socket."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

import httpx

DEFAULT_SOCKET_PATH = "/tmp/codaf-run/path-a.sock"  # noqa: S108


class PathAClientError(RuntimeError):
    """Raised when a Path A Unix-socket API call returns a non-2xx error."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"Path A error ({status_code}): {detail}")
        self.status_code = status_code
        self.detail = detail


class PathAClient:
    """Async client for the 6 non-privileged Path A routes over Unix domain socket ONLY."""

    def __init__(self, socket_path: str | None = None) -> None:
        self._socket_path = (
            socket_path or os.environ.get("CODAF_PATH_A_SOCKET") or DEFAULT_SOCKET_PATH
        )

    async def _call(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        transport = httpx.AsyncHTTPTransport(uds=self._socket_path)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://path-a.local",
            timeout=30.0,
        ) as client:
            resp = await client.request(method, path, json=json_body)
        if resp.status_code >= 400:
            detail = resp.text
            try:
                detail = str(resp.json().get("detail", resp.text))
            except Exception:  # noqa: S110
                pass
            raise PathAClientError(resp.status_code, detail)
        return dict(resp.json())

    async def list_factories(self) -> dict[str, Any]:
        return await self._call("GET", "/path-a/factories")

    async def draft_tickets(self, factory_id: str, prompt: str) -> dict[str, Any]:
        return await self._call(
            "POST",
            "/path-a/tickets/draft",
            json_body={"factory_id": factory_id, "prompt": prompt},
        )

    async def request_launch(self, factory_id: str, issues: list[int]) -> dict[str, Any]:
        return await self._call(
            "POST",
            "/path-a/runs/launch",
            json_body={"factory_id": factory_id, "issues": issues},
        )

    async def run_status(self, run_id: str) -> dict[str, Any]:
        return await self._call("GET", f"/path-a/runs/{run_id}")

    async def follow_run(self, run_id: str) -> dict[str, Any]:
        return await self._call("GET", f"/path-a/runs/{run_id}/follow")

    async def ask_non_code(self, factory_id: str, query: str) -> dict[str, Any]:
        return await self._call(
            "POST",
            "/path-a/ask",
            json_body={"factory_id": factory_id, "query": query},
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codaf", description="CoDAF Path A local Unix-socket CLI")
    parser.add_argument("--socket", default=None, help="Path to CODAF_PATH_A_SOCKET")
    sub = parser.add_subparsers(dest="group", required=True)

    p_fac = sub.add_parser("factories", help="Inspect CoDAF factories")
    p_fac_sub = p_fac.add_subparsers(dest="cmd", required=True)
    p_fac_sub.add_parser("list", help="List configured factories")

    p_tix = sub.add_parser("tickets", help="Draft candidate tickets (preview only)")
    p_tix_sub = p_tix.add_subparsers(dest="cmd", required=True)
    p_draft = p_tix_sub.add_parser("draft", help="Draft candidate tickets for owner approval")
    p_draft.add_argument("factory_id")
    p_draft.add_argument("prompt")

    p_runs = sub.add_parser("runs", help="Submit to Gate and inspect runs")
    p_runs_sub = p_runs.add_subparsers(dest="cmd", required=True)
    p_launch = p_runs_sub.add_parser("launch", help="Submit approved issues to the 6-check Gate")
    p_launch.add_argument("factory_id")
    p_launch.add_argument("issues", nargs="+", type=int)

    p_status = p_runs_sub.add_parser("status", help="Read run status")
    p_status.add_argument("run_id")

    p_follow = p_runs_sub.add_parser("follow", help="Read/stream run events")
    p_follow.add_argument("run_id")

    p_ask = sub.add_parser("ask", help="Ask a non-coding Genie One question")
    p_ask.add_argument("factory_id")
    p_ask.add_argument("query")

    return parser


async def run_cli(argv: list[str]) -> dict[str, Any]:
    args = build_parser().parse_args(argv)
    client = PathAClient(socket_path=args.socket)

    if args.group == "factories" and args.cmd == "list":
        return await client.list_factories()
    if args.group == "tickets" and args.cmd == "draft":
        return await client.draft_tickets(args.factory_id, args.prompt)
    if args.group == "runs" and args.cmd == "launch":
        return await client.request_launch(args.factory_id, args.issues)
    if args.group == "runs" and args.cmd == "status":
        return await client.run_status(args.run_id)
    if args.group == "runs" and args.cmd == "follow":
        return await client.follow_run(args.run_id)
    if args.group == "ask":
        return await client.ask_non_code(args.factory_id, args.query)
    raise ValueError(f"Unsupported command: {argv}")


def main(argv: list[str] | None = None) -> int:
    try:
        result = asyncio.run(run_cli(sys.argv[1:] if argv is None else argv))
    except PathAClientError as exc:
        print(json.dumps({"error": exc.detail, "status_code": exc.status_code}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
