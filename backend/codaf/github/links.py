"""Build GitHub web links only from trusted factory config (never from issue/ticket text)."""

from __future__ import annotations

import re
from urllib.parse import quote, urlencode

from codaf.db.repos import is_chat_issue
from codaf.github.vault import DEFAULT_GITHUB_HOST

_REPO_SEGMENT = re.compile(r"^(?!\.+$)[A-Za-z0-9_.-]+$")
_HOSTNAME = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?$")

# Longest prefilled `issues/new` link CoDAF hands out (browsers and GitHub reject longer URLs)
MAX_PREFILLED_URL_CHARS = 8000


def _https_web_base(host: str) -> str | None:
    """`https://<host>` for a bare hostname (optionally `https://`-prefixed), else None."""
    cleaned = host.strip().lower().rstrip("/").removeprefix("https://")
    if not _HOSTNAME.fullmatch(cleaned):
        return None
    return f"https://{cleaned}"


def _trusted_repo_base(repo: str | None, host: str) -> str | None:
    """`https://{host}/{owner}/{name}` for a validated `owner/name` repo, else None."""
    if not repo:
        return None
    parts = repo.split("/")
    if len(parts) != 2 or not all(_REPO_SEGMENT.fullmatch(p) for p in parts):
        return None
    base = _https_web_base(host)
    if base is None:
        return None
    return f"{base}/{parts[0]}/{parts[1]}"


def trusted_issue_url(
    repo: str | None,
    issue_number: int,
    *,
    host: str = DEFAULT_GITHUB_HOST,
) -> str | None:
    """`https://{host}/{owner}/{name}/issues/{N}` for a validated `owner/name` repo, else None.

    None for a chat ticket (#221): its number names no GitHub issue.
    """
    if issue_number <= 0 or is_chat_issue(issue_number):
        return None
    base = _trusted_repo_base(repo, host)
    return None if base is None else f"{base}/issues/{int(issue_number)}"


def trusted_new_issue_url(
    repo: str | None,
    *,
    title: str,
    body: str | None = None,
    host: str = DEFAULT_GITHUB_HOST,
) -> str | None:
    """Prefilled `https://{host}/{owner}/{name}/issues/new?title=..&body=..`, else None.

    Only the path comes from the factory's validated repo; title and body are percent-encoded
    query values (spaces as `%20`), so drafted text can never change where the link points.
    """
    base = _trusted_repo_base(repo, host)
    if base is None:
        return None
    query = {"title": title} if body is None else {"title": title, "body": body}
    return f"{base}/issues/new?{urlencode(query, quote_via=quote)}"
