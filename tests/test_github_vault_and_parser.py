"""TDD tests for in-memory GitHubTokenVault (no workflow scope) and ticket parser/hasher."""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest

from codaf.github.parser import (
    TicketDraft,
    compute_ticket_hash,
    parse_declared_paths,
    parse_depends_on,
    render_ticket_body,
)
from codaf.github.vault import GitHubAuthError, GitHubTokenVault


async def test_vault_device_flow_in_memory_only_and_rejects_workflow_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    poll_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        url = str(request.url)
        if url.endswith("/login/device/code"):
            return httpx.Response(
                200,
                json={
                    "device_code": "dev-code-1",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 900,
                    "interval": 5,
                },
            )
        if url.endswith("/login/oauth/access_token"):
            poll_count += 1
            if poll_count == 1:
                return httpx.Response(200, json={"error": "authorization_pending"})
            return httpx.Response(
                200,
                json={"access_token": "gho_memory_only_tok", "scope": "repo,read:org"},
            )
        if url.endswith("/user"):
            return httpx.Response(
                200,
                json={"login": "datasciencemonkey", "name": "Sathish", "email": "dev@example.com"},
            )
        return httpx.Response(404)

    vault = GitHubTokenVault(client_id="Iv1.test", transport=httpx.MockTransport(handler))
    assert vault.status()["authenticated"] is False

    # Reject requesting workflow scope up front
    with pytest.raises(GitHubAuthError, match="workflow"):
        await vault.start_device_flow(scopes=("repo", "workflow"))

    started = await vault.start_device_flow()
    assert started["user_code"] == "ABCD-1234"
    assert "device_code" not in started
    flow_id = started["flow_id"]

    pending = await vault.poll_device_flow(flow_id)
    assert pending["status"] == "pending"

    done = await vault.poll_device_flow(flow_id)
    assert done["status"] == "authenticated"
    assert done["login"] == "datasciencemonkey"
    assert "access_token" not in done
    assert "gho_memory_only_tok" not in str(vault.status())
    assert vault.get_token() == "gho_memory_only_tok"

    # Zero files written to disk & zero GH_TOKEN leaked into os.environ
    assert list(tmp_path.rglob("*")) == []
    assert os.environ.get("GH_TOKEN") != "gho_memory_only_tok"

    vault.clear()
    assert vault.status()["authenticated"] is False
    with pytest.raises(GitHubAuthError):
        vault.get_token()


async def test_vault_rejects_server_returned_workflow_scope() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/login/device/code"):
            return httpx.Response(
                200,
                json={
                    "device_code": "dev-code-2",
                    "user_code": "EFGH-5678",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 900,
                },
            )
        if str(request.url).endswith("/login/oauth/access_token"):
            return httpx.Response(
                200,
                json={"access_token": "gho_too_broad", "scope": "repo, workflow"},
            )
        return httpx.Response(404)

    vault = GitHubTokenVault(client_id="Iv1.test", transport=httpx.MockTransport(handler))
    started = await vault.start_device_flow()
    with pytest.raises(GitHubAuthError, match="workflow"):
        await vault.poll_device_flow(started["flow_id"])
    assert vault.status()["authenticated"] is False


def test_ticket_render_parse_and_toctou_hash() -> None:
    draft = TicketDraft(
        title="Add Gate Check #6",
        goal="Enforce sign-in runway before launching runs.",
        acceptance_criteria=["Checks remaining_ttl >= wall_clock_limit", "Unit tests pass"],
        declared_paths=["backend/codaf/gate/", "tests/test_gate*.py"],
        depends_on=[4, 12],
    )
    body = render_ticket_body(draft)
    assert parse_depends_on(body) == [4, 12]
    assert parse_declared_paths(body) == ["backend/codaf/gate/", "tests/test_gate*.py"]

    assert parse_depends_on("Depends on: none\n") == []
    assert parse_depends_on("Depends on: #1, 3, #1\n") == [1, 3]

    h1 = compute_ticket_hash(draft.title, body)
    h2 = compute_ticket_hash(draft.title + " edited", body)
    h3 = compute_ticket_hash(draft.title, body + "\nextra")
    assert h1 != h2
    assert h1 != h3


async def test_github_vault_keeps_device_code_server_side_and_refuses_session_swap() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u.endswith("/login/device/code"):
            return httpx.Response(
                200,
                json={
                    "device_code": "secret-server-device-code",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 600,
                },
            )
        if u.endswith("/login/oauth/access_token"):
            assert "secret-server-device-code" in request.content.decode("utf-8")
            return httpx.Response(
                200, json={"access_token": "gho_owner_tok", "scope": "repo,read:org"}
            )
        if u.endswith("/user"):
            return httpx.Response(
                200, json={"login": "owner-gh", "name": "Owner", "email": "owner@example.com"}
            )
        return httpx.Response(404)

    vault = GitHubTokenVault(client_id="Iv1.test", transport=httpx.MockTransport(handler))
    started = await vault.start_device_flow()
    assert "flow_id" in started
    assert "device_code" not in started

    # Client-supplied arbitrary device_code / unknown flow_id rejected
    with pytest.raises(GitHubAuthError, match="flow"):
        await vault.poll_device_flow("secret-server-device-code")

    done = await vault.poll_device_flow(started["flow_id"])
    assert done["status"] == "authenticated"

    # Attempting to poll another flow while already authenticated MUST fail (no session swap!)
    started2 = await vault.start_device_flow()
    with pytest.raises(GitHubAuthError, match="already authenticated"):
        await vault.poll_device_flow(started2["flow_id"])
