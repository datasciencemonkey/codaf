"""Build GitHub web links only from trusted factory config (never from issue/ticket text)."""

from __future__ import annotations

import re

from codaf.github.vault import DEFAULT_GITHUB_HOST

_REPO_SEGMENT = re.compile(r"^(?!\.+$)[A-Za-z0-9_.-]+$")
_HOSTNAME = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?$")


def _https_web_base(host: str) -> str | None:
    """`https://<host>` for a bare hostname (optionally `https://`-prefixed), else None."""
    cleaned = host.strip().lower().rstrip("/").removeprefix("https://")
    if not _HOSTNAME.fullmatch(cleaned):
        return None
    return f"https://{cleaned}"


def trusted_issue_url(
    repo: str | None,
    issue_number: int,
    *,
    host: str = DEFAULT_GITHUB_HOST,
) -> str | None:
    """`https://{host}/{owner}/{name}/issues/{N}` for a validated `owner/name` repo, else None."""
    if not repo or issue_number <= 0:
        return None
    parts = repo.split("/")
    if len(parts) != 2 or not all(_REPO_SEGMENT.fullmatch(p) for p in parts):
        return None
    base = _https_web_base(host)
    if base is None:
        return None
    return f"{base}/{parts[0]}/{parts[1]}/issues/{int(issue_number)}"
