"""100% in-process httpx GitHub REST & Git Data API client (zero subprocess GH_TOKEN)."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

# GitHubAPIError lives in codaf.github.errors; importing it here keeps the historical
# ``from codaf.github.client import GitHubAPIError`` path working for existing callers.
from codaf.github.errors import (
    GitHubAPIError,
    GitHubRateLimitError,
    is_rate_limited,
    parse_retry_after_seconds,
    safe_upstream_message,
    translate_transport_errors,
)
from codaf.github.vault import GitHubTokenVault, api_base_url


class SignedCommitRequiredError(GitHubAPIError):
    """Raised when a repo ruleset requires signed commits (routed cleanly to needs_human)."""


@dataclass(frozen=True, slots=True)
class FileChange:
    """Single file addition/modification (content=bytes) or deletion (content=None).

    ``old_sha``: the path's blob before the change, None when it did not exist (#313: a
    follow-up PR checks the default branch still holds it).
    """

    path: str
    content: bytes | None
    mode: str = "100644"
    old_sha: str | None = None


class GitHubClient:
    """In-process async GitHub REST + Git Data API client backed by GitHubTokenVault."""

    def __init__(
        self,
        vault: GitHubTokenVault,
        *,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._vault = vault
        self._base = api_base_url(vault.host)
        self._transport = transport
        self._timeout = timeout_seconds

    @staticmethod
    def _headers(token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        """Send one request; raises GitHubAuthError / GitHubRateLimitError / GitHubAPIError /
        GitHubTimeoutError / GitHubNetworkError — all with token-free messages."""
        url = f"{self._base}{path}"
        token = self._vault.get_token()
        with translate_transport_errors(f"{method} {path}"):
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout
            ) as client:
                resp = await client.request(
                    method,
                    url,
                    headers=self._headers(token),
                    params=params,
                    json=json_body,
                )
        if resp.status_code >= 400:
            if is_rate_limited(resp):
                raise GitHubRateLimitError(
                    resp.status_code,
                    retry_after_seconds=parse_retry_after_seconds(resp.headers),
                )
            msg = safe_upstream_message(resp, secret=token)
            if "signature" in msg.lower() or "signed commit" in msg.lower():
                raise SignedCommitRequiredError(resp.status_code, msg)
            raise GitHubAPIError(resp.status_code, msg)
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()

    async def get_issue(self, repo: str, issue_number: int) -> dict[str, Any]:
        return dict(await self._request("GET", f"/repos/{repo}/issues/{issue_number}"))

    async def list_open_issues(self, repo: str, *, per_page: int = 50) -> list[dict[str, Any]]:
        raw = await self._request(
            "GET",
            f"/repos/{repo}/issues",
            params={"state": "open", "per_page": per_page},
        )
        return [item for item in raw if "pull_request" not in item]

    async def create_issue(
        self,
        repo: str,
        *,
        title: str,
        body: str,
        labels: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"title": title, "body": body}
        if labels:
            payload["labels"] = labels
        return dict(await self._request("POST", f"/repos/{repo}/issues", json_body=payload))

    async def set_labels(self, repo: str, issue_number: int, labels: list[str]) -> list[str]:
        data = await self._request(
            "PUT",
            f"/repos/{repo}/issues/{issue_number}/labels",
            json_body={"labels": labels},
        )
        return [str(x["name"]) for x in (data or [])]

    async def is_issue_satisfied(self, repo: str, issue_number: int) -> bool:
        """Gate #2: true ONLY if issue is closed with state_reason=='completed' or merged PR."""
        issue = await self.get_issue(repo, issue_number)
        if issue.get("state") == "closed" and issue.get("state_reason") == "completed":
            return True
        if issue.get("pull_request") and issue.get("pull_request", {}).get("merged_at"):
            return True
        return False

    async def pull_request_state(self, repo: str, number: int) -> str:
        """``open``, ``merged`` or ``closed`` (closed without merging), as GitHub says now."""
        pr = await self._request("GET", f"/repos/{repo}/pulls/{int(number)}")
        if pr.get("merged") is True or pr.get("merged_at"):
            return "merged"
        return "closed" if pr.get("state") == "closed" else "open"

    async def branch_head(self, repo: str, branch: str) -> str | None:
        """The commit ``branch`` points at on GitHub now, None when there is no such branch."""
        try:
            ref = await self._request("GET", f"/repos/{repo}/git/ref/heads/{quote(branch)}")
        except GitHubAPIError as exc:
            if exc.status_code == 404:
                return None
            raise
        return str(ref["object"]["sha"])

    async def commit_message(self, repo: str, sha: str) -> str:
        """A commit's message on GitHub."""
        commit = await self._request("GET", f"/repos/{repo}/git/commits/{sha}")
        message = commit.get("message") if isinstance(commit, dict) else None
        return message if isinstance(message, str) else ""

    async def blob_sha_at(self, repo: str, ref: str, path: str) -> str | None:
        """The blob ``path`` holds at ``ref`` on GitHub, None when it is absent ("" when it is
        not a plain file: a directory, a symlink or a submodule matches no blob)."""
        try:
            entry = await self._request(
                "GET", f"/repos/{repo}/contents/{quote(path)}", params={"ref": ref}
            )
        except GitHubAPIError as exc:
            if exc.status_code == 404:
                return None
            raise
        if isinstance(entry, dict) and entry.get("type") == "file":
            return str(entry.get("sha") or "")
        return ""

    async def push_changes_via_git_data_api(
        self,
        *,
        repo: str,
        base_sha: str,
        branch: str,
        commit_message: str,
        changes: list[FileChange],
        parent_sha: str | None = None,
    ) -> str:
        """Push verified file changes via Git Data API with normalized owner author/committer.

        ``changes`` apply to ``base_sha``'s tree. The commit's parent is ``parent_sha``
        (``base_sha`` by default): an open chat's later push parents on the PR branch's head
        (#313). An existing branch moves only as a fast-forward (``force: false``).
        """
        base_commit = await self._request("GET", f"/repos/{repo}/git/commits/{base_sha}")
        base_tree_sha = str(base_commit["tree"]["sha"])

        tree_entries: list[dict[str, Any]] = []
        for change in changes:
            if change.content is None:
                tree_entries.append(
                    {
                        "path": change.path,
                        "mode": change.mode,
                        "type": "blob",
                        "sha": None,
                    }
                )
            else:
                blob = await self._request(
                    "POST",
                    f"/repos/{repo}/git/blobs",
                    json_body={
                        "content": base64.b64encode(change.content).decode("ascii"),
                        "encoding": "base64",
                    },
                )
                tree_entries.append(
                    {
                        "path": change.path,
                        "mode": change.mode,
                        "type": "blob",
                        "sha": str(blob["sha"]),
                    }
                )

        new_tree = await self._request(
            "POST",
            f"/repos/{repo}/git/trees",
            json_body={"base_tree": base_tree_sha, "tree": tree_entries},
        )

        ident = self._vault.identity
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        person = {
            "name": ident.name if ident else "CoDAF Owner",
            "email": ident.email if ident else "owner@users.noreply.github.com",
            "date": now_iso,
        }
        new_commit = await self._request(
            "POST",
            f"/repos/{repo}/git/commits",
            json_body={
                "message": commit_message,
                "tree": str(new_tree["sha"]),
                "parents": [parent_sha or base_sha],
                "author": person,
                "committer": person,
            },
        )
        commit_sha = str(new_commit["sha"])

        ref_name = f"refs/heads/{branch}"
        try:
            await self._request(
                "POST",
                f"/repos/{repo}/git/refs",
                json_body={"ref": ref_name, "sha": commit_sha},
            )
        except GitHubAPIError as exc:
            if exc.status_code == 422 and "already exists" in exc.message.lower():
                await self._request(
                    "PATCH",
                    f"/repos/{repo}/git/refs/heads/{branch}",
                    json_body={"sha": commit_sha, "force": False},
                )
            else:
                raise
        return commit_sha

    async def ensure_pull_request(
        self,
        *,
        repo: str,
        head_branch: str,
        base_branch: str,
        title: str,
        body: str,
    ) -> dict[str, Any]:
        """Idempotently open a PR: returns existing open PR for head_branch if already present."""
        owner = repo.split("/", 1)[0]
        existing = await self._request(
            "GET",
            f"/repos/{repo}/pulls",
            params={"head": f"{owner}:{head_branch}", "state": "open"},
        )
        if existing:
            pr = existing[0]
            return {"number": int(pr["number"]), "url": str(pr["html_url"]), "created": False}

        created = await self._request(
            "POST",
            f"/repos/{repo}/pulls",
            json_body={
                "title": title,
                "body": body,
                "head": head_branch,
                "base": base_branch,
            },
        )
        return {
            "number": int(created["number"]),
            "url": str(created["html_url"]),
            "created": True,
        }
