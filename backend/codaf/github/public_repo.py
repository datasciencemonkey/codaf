"""Repos named in chat (#221): parsed with the Sandbox clone rules, checked to exist publicly.

``dispatch_run(repo, intent)`` takes a repo straight from the owner's message, so before it
proposes anything it (1) accepts only what a worker could clone (``public_clone_url``:
``owner/name`` or a plain ``https://github.com/owner/name`` URL) and (2) asks GitHub whether that
public repo exists. The check is the anonymous git smart-HTTP ref advertisement (what
``git ls-remote`` reads), done in process with ``httpx`` and a timeout: no token, no subprocess,
and no REST API rate limit.
GitHub answers 401 "Repository not found." for a missing or private repo, so the agent can say it
cannot find the repo instead of a run failing later with a raw 404.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import httpx

from codaf.execution.sandbox import SandboxRunError, public_clone_url

LOOKUP_TIMEOUT_SECONDS = 5.0
# The default branch is in the first pkt-line (HEAD plus capabilities); never read further.
_ADVERTISEMENT_READ_BYTES = 8192
_ADVERTISEMENT_TYPE = "application/x-git-upload-pack-advertisement"
_SYMREF_RE = re.compile(rb"symref=HEAD:refs/heads/([A-Za-z0-9._/-]{1,200})")
_GITHUB_PREFIX = "https://github.com/"

RepoStatus = Literal["found", "not_found", "unavailable"]


@dataclass(frozen=True, slots=True)
class PublicRepo:
    status: RepoStatus
    slug: str
    default_branch: str | None = None


def _address_bar_form(repo: str) -> str:
    """``https://github.com/owner/name`` for what a browser shows (no scheme, a trailing slash,
    ``/tree/...``); anything else unchanged, so the clone rules still judge it."""
    text = repo.strip()
    if text.lower().startswith("github.com/"):
        text = f"https://{text}"
    parts = urlsplit(text)
    segments = [s for s in parts.path.split("/") if s]
    if (
        parts.scheme == "https"
        and parts.netloc == "github.com"
        and not parts.query
        and not parts.fragment
        and len(segments) >= 2
    ):
        return f"https://github.com/{segments[0]}/{segments[1]}"
    return text


def repo_slug(repo: str) -> str:
    """``owner/name`` for a repo a worker can clone; ValueError for anything else."""
    try:
        url = public_clone_url(_address_bar_form(repo or ""))
    except SandboxRunError as exc:
        raise ValueError(str(exc)) from None
    return url.removeprefix(_GITHUB_PREFIX).removesuffix(".git")


def owner_name(repo: str) -> str:
    """``owner/name`` for any repo ``repo_slug`` accepts (a GitHub URL too), else ``repo``
    unchanged: the GitHub REST paths are ``/repos/<owner>/<name>/...`` (#282), while the clone
    rules still judge (and refuse) anything else at launch."""
    try:
        return repo_slug(repo)
    except ValueError:
        return repo


async def lookup_public_repo(
    slug: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = LOOKUP_TIMEOUT_SECONDS,
) -> PublicRepo:
    """Whether the public GitHub repo ``slug`` exists, and its default branch when it says.

    ``not_found`` only on GitHub's own answer (401 or 404); a timeout, a network error or any
    other status is ``unavailable``, so the caller never mistakes an outage for a missing repo.
    """
    url = f"{public_clone_url(slug)}/info/refs"
    try:
        async with (
            httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=True) as c,
            c.stream("GET", url, params={"service": "git-upload-pack"}) as resp,
        ):
            if resp.status_code in {401, 404}:
                return PublicRepo("not_found", slug)
            content_type = resp.headers.get("content-type", "")
            if (
                resp.status_code != 200
                or resp.url.host != "github.com"
                or not content_type.startswith(_ADVERTISEMENT_TYPE)
            ):
                return PublicRepo("unavailable", slug)
            head = b""
            async for chunk in resp.aiter_bytes():
                head += chunk
                if len(head) >= _ADVERTISEMENT_READ_BYTES:
                    break
    except httpx.HTTPError:
        return PublicRepo("unavailable", slug)
    match = _SYMREF_RE.search(head[:_ADVERTISEMENT_READ_BYTES])
    return PublicRepo("found", slug, match.group(1).decode() if match else None)
