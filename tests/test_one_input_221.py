"""TDD (#221): one input. Repos come from chat (``dispatch_run(repo, intent)``), each run keeps
its own intent, and the proposal still goes intake → owner approval → 6-check Gate.

Real embedded Postgres; ``httpx.MockTransport`` stands in for GitHub. No live calls.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import psycopg
import pytest

from codaf.agentbricks.tools import dispatch_run
from codaf.db.repos import FactoryConfig, FactoryRepo, is_chat_issue
from codaf.github.parser import compute_ticket_hash
from codaf.github.public_repo import PublicRepo, lookup_public_repo, repo_slug

REPO = "datasciencemonkey/partyfact-live-test"
_ADVERT = (
    b"001e# service=git-upload-pack\n0000015991be183606b76c93bbf64ff6cfb2c6cab144f190 HEAD\x00"
    b"multi_ack thin-pack symref=HEAD:refs/heads/trunk agent=git/github-g1\n"
)


def test_chat_repos_are_parsed_with_the_sandbox_clone_rules() -> None:
    assert repo_slug(f" https://github.com/{REPO}.git ") == REPO
    assert repo_slug(f"{REPO}.git") == REPO
    with pytest.raises(ValueError, match="only public GitHub repos"):
        repo_slug("https://gitlab.com/acme/x")


def _github(
    status: int, body: bytes = b"", content_type: str = "text/plain"
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/{REPO}.git/info/refs"
        assert request.url.params["service"] == "git-upload-pack"
        assert "authorization" not in request.headers  # anonymous: never a token
        return httpx.Response(status, content=body, headers={"content-type": content_type})

    return httpx.MockTransport(handler)


def _timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("slow", request=request)


@pytest.mark.parametrize(
    ("transport", "expected"),
    [
        (
            _github(200, _ADVERT, "application/x-git-upload-pack-advertisement"),
            PublicRepo("found", REPO, "trunk"),
        ),
        (_github(401, b"Repository not found."), PublicRepo("not_found", REPO)),
        (_github(503, b"unicorn"), PublicRepo("unavailable", REPO)),
        (_github(200, b"<html>", "text/html"), PublicRepo("unavailable", REPO)),
        (httpx.MockTransport(_timeout), PublicRepo("unavailable", REPO)),
    ],
)
async def test_the_repo_check_reads_githubs_anonymous_ref_advertisement(
    transport: httpx.MockTransport, expected: PublicRepo
) -> None:
    assert await lookup_public_repo(REPO, transport=transport) == expected


# --- dispatch_run(repo, intent) ------------------------------------------------------------

OWNER = "owner-42"
INTENT = "add a farewell(name) function with a test"


class _Lookup:
    """A fake GitHub repo check: answers ``status`` and records the slugs it was asked."""

    def __init__(self, status: str = "found", branch: str | None = "trunk") -> None:
        self.status, self.branch = status, branch
        self.asked: list[str] = []

    async def __call__(self, slug: str) -> PublicRepo:
        self.asked.append(slug)
        return PublicRepo(self.status, slug, self.branch if self.status == "found" else None)  # type: ignore[arg-type]


async def _rows(db: psycopg.AsyncConnection, sql: str) -> list[tuple[Any, ...]]:
    cur = await db.execute(sql)
    return list(await cur.fetchall())


async def test_dispatch_run_proposes_one_unapproved_chat_ticket_on_the_repos_own_factory(
    db_conn: psycopg.AsyncConnection,
) -> None:
    first = await dispatch_run(
        db_conn, owner_user=OWNER, repo=f"https://github.com/{REPO}", intent=INTENT,
        lookup=_Lookup(),
    )
    again = await dispatch_run(
        db_conn, owner_user=OWNER, repo=REPO, intent=INTENT, lookup=_Lookup()
    )

    assert first["status"] == "pending_owner_approval" and first["repo"] == REPO
    assert again["intake_id"] == first["intake_id"]  # the same ask is one proposal
    # The repo's invisible factory: a Sandbox target on the branch GitHub named as default
    [(factory_id, config, owner)] = await _rows(
        db_conn, "SELECT factory_id, config, owner FROM codaf.factories"
    )
    assert owner == OWNER
    assert (config["repo"], config["execution_target"], config["default_branch"]) == (
        REPO, "sandbox", "trunk"
    )
    # One chat ticket, not approved: only the owner's approval lets the Gate start it
    [(number, title, intent, paths, approved_by, body_hash)] = await _rows(
        db_conn,
        "SELECT issue_number, title, intent, paths, approved_by, body_hash FROM codaf.tickets",
    )
    assert is_chat_issue(number) and (title, intent) == (INTENT, INTENT)
    assert paths == config["allowed_paths"] and approved_by is None
    assert body_hash == compute_ticket_hash(title, intent)
    assert await _rows(db_conn, "SELECT source, state, body, factory_id FROM codaf.intake") == [
        ("main_agent", "queued", json.dumps({"action": "launch", "issues": [number]}), factory_id)
    ]
    assert await _rows(db_conn, "SELECT run_id FROM codaf.runs") == []


async def test_dispatch_run_reuses_the_owners_factory_for_that_repo_unchanged(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Invariants 4 and 7: the repo's own allowed_paths and preference scope still apply."""
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="mine", team_id="default", launched_by=OWNER, owner=OWNER, name="Mine",
        config=FactoryConfig(intent="Ship", repo=REPO.upper(), allowed_paths=["src/**"]),
    )
    res = await dispatch_run(db_conn, owner_user=OWNER, repo=REPO, intent=INTENT, lookup=_Lookup())
    assert res["status"] == "pending_owner_approval"
    assert await _rows(db_conn, "SELECT factory_id, config_version FROM codaf.factories") == [
        ("mine", 1)
    ]
    assert await _rows(db_conn, "SELECT factory_id, paths FROM codaf.tickets") == [
        ("mine", ["src/**"])
    ]


@pytest.mark.parametrize(
    ("repo", "lookup", "status"),
    [
        ("gitlab.com/acme/x", _Lookup(), "invalid_repo"),
        (REPO, _Lookup("not_found"), "repo_not_found"),
        (REPO, _Lookup("unavailable"), "repo_check_unavailable"),
    ],
)
async def test_dispatch_run_refuses_a_repo_it_cannot_find_and_records_nothing(
    db_conn: psycopg.AsyncConnection, repo: str, lookup: _Lookup, status: str
) -> None:
    res = await dispatch_run(db_conn, owner_user=OWNER, repo=repo, intent=INTENT, lookup=lookup)
    assert res["status"] == status
    assert lookup.asked == ([] if status == "invalid_repo" else [REPO])
    with pytest.raises(ValueError, match="intent"):
        await dispatch_run(db_conn, owner_user=OWNER, repo=REPO, intent="  ", lookup=_Lookup())
    for table in ("factories", "tickets", "intake"):
        assert await _rows(db_conn, f"SELECT * FROM codaf.{table}") == []  # noqa: S608
