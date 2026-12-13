"""TDD tests for 6-command Path A `codaf` CLI over real pre-bound 0600 Unix domain socket."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path

import httpx
import pytest

from codaf.cli import PathAClientError, run_cli
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore
from codaf.server import DualListenerServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def test_path_a_cli_all_6_commands_over_real_unix_socket(tmp_path: Path) -> None:
    sock_path = tmp_path / "sock" / "path-a.sock"
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
            "CODAF_PORT": str(_free_port()),
            "CODAF_PATH_A_SOCKET": str(sock_path),
        }
    )
    server = DualListenerServer(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(state="RUNNING"),
    )
    task = asyncio.create_task(server.serve())
    try:
        await asyncio.wait_for(server.ready.wait(), timeout=5.0)
        base = ["--socket", str(sock_path)]

        r1 = await run_cli([*base, "factories", "list"])
        assert r1["principal"] == "loopback_cli"

        r2 = await run_cli([*base, "tickets", "draft", "f1", "Add widget"])
        assert r2["status"] == "drafted_pending_owner_approval"

        r3 = await run_cli([*base, "runs", "launch", "f1", "10", "11"])
        assert len(r3["results"]) == 2
        assert all(item["status"] == "needs_approval" for item in r3["results"])

        r4 = await run_cli([*base, "runs", "status", "run-1"])
        assert r4["run_id"] == "run-1"

        r5 = await run_cli([*base, "runs", "follow", "run-1"])
        assert r5["run_id"] == "run-1"

        r6 = await run_cli([*base, "ask", "f1", "What tables exist?"])
        assert r6["status"] == "queued_non_code"

        # Negative check: privileged routes return 404 even with forged X-Forwarded-User
        transport = httpx.AsyncHTTPTransport(uds=str(sock_path))
        async with httpx.AsyncClient(transport=transport, base_url="http://path-a.local") as c:
            for priv in (
                "/api/tickets/f1/1/approve",
                "/api/runs/r1/input",
                "/api/preferences/p1/promote",
            ):
                resp = await c.post(priv, headers={"X-Forwarded-User": "owner-42"})
                assert resp.status_code == 404
    finally:
        server.request_shutdown()
        await asyncio.wait_for(task, timeout=5.0)


async def test_path_a_returns_503_auth_required_in_interactive_obo_only_mode(
    tmp_path: Path,
) -> None:
    sock_path = tmp_path / "sock_obo" / "path-a.sock"
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
            "CODAF_PORT": str(_free_port()),
            "CODAF_PATH_A_SOCKET": str(sock_path),
        }
    )
    server = DualListenerServer(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(state="INTERACTIVE_OBO_ONLY", remaining_ttl_seconds=0),
    )
    task = asyncio.create_task(server.serve())
    try:
        await asyncio.wait_for(server.ready.wait(), timeout=5.0)
        base = ["--socket", str(sock_path)]

        # Read-only works in INTERACTIVE_OBO_ONLY
        r_read = await run_cli([*base, "factories", "list"])
        assert r_read["principal"] == "loopback_cli"

        # Write/LLM operations return 503 auth_required cleanly
        for cmd in (
            [*base, "tickets", "draft", "f1", "Add widget"],
            [*base, "runs", "launch", "f1", "10"],
            [*base, "ask", "f1", "Revenue?"],
        ):
            with pytest.raises(PathAClientError) as exc_info:
                await run_cli(cmd)
            assert exc_info.value.status_code == 503
            assert "auth_required" in exc_info.value.detail
    finally:
        server.request_shutdown()
        await asyncio.wait_for(task, timeout=5.0)


def test_packaged_codaf_skill_md_exists_and_enforces_path_a() -> None:
    skill = Path("skills/codaf/SKILL.md").read_text(encoding="utf-8")
    assert "CODAF_PATH_A_SOCKET" in skill
    assert "NEVER create Databricks Sandboxes directly" in skill
    assert "codaf runs launch" in skill
