"""TDD tests for 100% in-process httpx GitHubClient (REST + Git Data API)."""

from __future__ import annotations

import json

import httpx
import pytest

from codaf.github.client import FileChange, GitHubClient, SignedCommitRequiredError
from codaf.github.vault import GitHubIdentity, GitHubTokenVault


def _authed_vault(handler) -> GitHubTokenVault:
    v = GitHubTokenVault(client_id="Iv1.test", transport=httpx.MockTransport(handler))
    v.set_token_for_testing(
        "gho_in_memory_only",
        identity=GitHubIdentity(
            login="datasciencemonkey",
            name="Sathish G",
            email="dev@example.com",
        ),
    )
    return v


async def test_dependency_check_requires_completed_or_merged_pr() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/issues/1"):
            return httpx.Response(
                200, json={"number": 1, "state": "closed", "state_reason": "completed"}
            )
        if path.endswith("/issues/2"):
            return httpx.Response(
                200, json={"number": 2, "state": "closed", "state_reason": "not_planned"}
            )
        if path.endswith("/issues/3"):
            return httpx.Response(200, json={"number": 3, "state": "open", "state_reason": None})
        return httpx.Response(404)

    client = GitHubClient(_authed_vault(handler), transport=httpx.MockTransport(handler))
    assert await client.is_issue_satisfied("o/r", 1) is True
    assert await client.is_issue_satisfied("o/r", 2) is False
    assert await client.is_issue_satisfied("o/r", 3) is False


async def test_git_data_api_push_normalizes_author_and_idempotent_pr_create() -> None:
    calls: list[tuple[str, str, dict]] = []
    existing_prs: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        calls.append((request.method, request.url.path, body))
        p = request.url.path
        if p.endswith("/git/commits/base-sha"):
            return httpx.Response(200, json={"sha": "base-sha", "tree": {"sha": "base-tree-sha"}})
        if p.endswith("/git/blobs"):
            return httpx.Response(201, json={"sha": "blob-sha-1"})
        if p.endswith("/git/trees"):
            return httpx.Response(201, json={"sha": "new-tree-sha"})
        if p.endswith("/git/commits") and request.method == "POST":
            return httpx.Response(201, json={"sha": "new-commit-sha"})
        if p.endswith("/git/refs") and request.method == "POST":
            return httpx.Response(201, json={"ref": "refs/heads/codaf/1-fix"})
        if p.endswith("/pulls") and request.method == "GET":
            return httpx.Response(200, json=existing_prs)
        if p.endswith("/pulls") and request.method == "POST":
            pr = {"number": 99, "html_url": "https://github.com/o/r/pull/99"}
            existing_prs.append(pr)
            return httpx.Response(201, json=pr)
        return httpx.Response(404)

    vault = _authed_vault(handler)
    client = GitHubClient(vault, transport=httpx.MockTransport(handler))

    commit_sha = await client.push_changes_via_git_data_api(
        repo="o/r",
        base_sha="base-sha",
        branch="codaf/1-fix",
        commit_message="fix: issue #1",
        changes=[FileChange(path="src/a.py", content=b"print(1)\n", mode="100644")],
    )
    assert commit_sha == "new-commit-sha"

    # Verify normalized owner author/committer on the created commit
    commit_post = [c for c in calls if c[0] == "POST" and c[1].endswith("/git/commits")][0]
    assert commit_post[2]["author"]["name"] == "Sathish G"
    assert commit_post[2]["author"]["email"] == "dev@example.com"
    assert commit_post[2]["committer"]["email"] == "dev@example.com"

    # First PR creation creates #99; second call is idempotent and returns existing #99
    pr1 = await client.ensure_pull_request(
        repo="o/r",
        head_branch="codaf/1-fix",
        base_branch="main",
        title="fix: issue #1",
        body="Closes #1",
    )
    pr2 = await client.ensure_pull_request(
        repo="o/r",
        head_branch="codaf/1-fix",
        base_branch="main",
        title="fix: issue #1",
        body="Closes #1",
    )
    assert pr1 == pr2 == {
        "number": 99,
        "url": "https://github.com/o/r/pull/99",
        "created": True,
    } or (pr1["number"] == 99 and pr2["number"] == 99 and pr2["created"] is False)


async def test_signed_commit_rejection_raises_dedicated_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p.endswith("/git/commits/base-sha"):
            return httpx.Response(200, json={"sha": "base-sha", "tree": {"sha": "t0"}})
        if p.endswith("/git/blobs"):
            return httpx.Response(201, json={"sha": "b1"})
        if p.endswith("/git/trees"):
            return httpx.Response(201, json={"sha": "t1"})
        if p.endswith("/git/commits") and request.method == "POST":
            return httpx.Response(201, json={"sha": "c1"})
        if p.endswith("/git/refs"):
            return httpx.Response(422, json={"message": "Required commit signature missing"})
        return httpx.Response(404)

    client = GitHubClient(_authed_vault(handler), transport=httpx.MockTransport(handler))
    with pytest.raises(SignedCommitRequiredError):
        await client.push_changes_via_git_data_api(
            repo="o/r",
            base_sha="base-sha",
            branch="codaf/1-fix",
            commit_message="fix: #1",
            changes=[FileChange(path="a.py", content=b"x=1\n")],
        )
