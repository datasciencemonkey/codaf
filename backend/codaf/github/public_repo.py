"""Repos named in chat (#221): parsed with the Sandbox clone rules, checked to exist publicly.

``dispatch_run(repo, intent)`` takes a repo straight from the owner's message, so before it
proposes anything it (1) accepts only what a worker could clone (``clone_url``:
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

DEFAULT_GITHUB_HOST = "github.com"
LOOKUP_TIMEOUT_SECONDS = 5.0
# The default branch is in the first pkt-line (HEAD plus capabilities); never read further.
_ADVERTISEMENT_READ_BYTES = 8192
_ADVERTISEMENT_TYPE = "application/x-git-upload-pack-advertisement"
_SYMREF_RE = re.compile(rb"symref=HEAD:refs/heads/([A-Za-z0-9._/-]{1,200})")
_GITHUB_PREFIX = "https://github.com/"
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
# "acme/.git": nothing is left of the name without its suffix, however often that repeats
_NO_NAME_RE = re.compile(r"/(?:\.git)+$")
_CLONE_PATH_RE = re.compile(r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?(\.git)?$")

RepoStatus = Literal["found", "not_found", "unavailable"]


@dataclass(frozen=True, slots=True)
class PublicRepo:
    status: RepoStatus
    slug: str
    default_branch: str | None = None


class UnsupportedRepoError(ValueError):
    """Not a repo a worker can clone."""


def clone_url(repo: str) -> str:
    """HTTPS clone URL for a public GitHub repo given as ``owner/name`` or a plain https URL.

    No credentials, query, fragment or custom port are accepted: workers never hold git
    credentials, and private repos (the app-built bundle, spec §8) are deferred past v1.
    """
    repo = (repo or "").strip()
    if _REPO_SLUG_RE.match(repo) and ".." not in repo and not _NO_NAME_RE.search(repo):
        return f"https://github.com/{repo.removesuffix('.git')}.git"
    parts = urlsplit(repo)
    if (
        parts.scheme == "https"
        and parts.hostname == "github.com"
        and parts.username is None
        and parts.password is None
        and parts.port is None
        and not parts.query
        and not parts.fragment
        and _CLONE_PATH_RE.match(parts.path)
        and ".." not in parts.path
        and not _NO_NAME_RE.search(parts.path)
    ):
        return f"https://github.com{parts.path.removesuffix('.git')}.git"
    raise UnsupportedRepoError(f"only public GitHub repos are supported in v1, got {repo!r}")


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
        url = clone_url(_address_bar_form(repo or ""))
    except UnsupportedRepoError as exc:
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
    url = f"{clone_url(slug)}/info/refs"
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
