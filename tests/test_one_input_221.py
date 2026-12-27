"""TDD (#221): one input. Repos come from chat (``dispatch_run(repo, intent)``), each run keeps
its own intent, and the proposal still goes intake → owner approval → 6-check Gate.

Real embedded Postgres; ``httpx.MockTransport`` stands in for GitHub. No live calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo, is_chat_issue
from codaf.developer.agent.tools import dispatch_run
from codaf.github.parser import compute_ticket_hash
from codaf.github.public_repo import PublicRepo, lookup_public_repo, repo_slug
from codaf.protocols import FakeCredentialBroker
from test_worker_publish_145 import OWNER as PUB_OWNER
from test_worker_publish_145 import REPO as PUB_REPO
from test_worker_publish_145 import _committing_agent, _drive, _Rig, _worker

REPO = "datasciencemonkey/partyfact-live-test"
_ADVERT = (
    b"001e# service=git-upload-pack\n0000015991be183606b76c93bbf64ff6cfb2c6cab144f190 HEAD\x00"
    b"multi_ack thin-pack symref=HEAD:refs/heads/trunk agent=git/github-g1\n"
)


def test_chat_repos_are_parsed_with_the_sandbox_clone_rules() -> None:
    assert repo_slug(f" https://github.com/{REPO}.git ") == REPO
    assert repo_slug(f"{REPO}.git") == REPO
    # what a browser's address bar holds: trailing slash, a tree path, no scheme
    assert repo_slug(f"https://github.com/{REPO}/tree/main/src") == REPO
    assert repo_slug(f"github.com/{REPO}/") == REPO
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


def _app(db: psycopg.AsyncConnection) -> Any:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": PUB_OWNER})
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_conn = db
    return app


async def _call(app: Any, method: str, path: str, body: Any = None) -> Any:
    csrf = issue_csrf_token(app.state.settings.csrf_secret, PUB_OWNER)
    headers = {
        "X-Forwarded-User": PUB_OWNER, "Origin": "http://localhost:8000", "X-CoDAF-CSRF": csrf
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url="http://localhost:8000",
    ) as client:
        resp = await client.request(method, path, json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_dispatch_run_proposes_one_unapproved_chat_ticket_on_the_repos_own_factory(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # Whitespace (newlines too) collapses: the approval card shows the whole ask on one line
    first = await dispatch_run(
        db_conn, via="app", owner_user=OWNER, repo=f"https://github.com/{REPO}",
        intent=INTENT.replace(" with", "\n\n   with"), lookup=_Lookup(),
    )
    again = await dispatch_run(
        db_conn, via="app", owner_user=OWNER, repo=REPO, intent=INTENT, lookup=_Lookup()
    )

    assert first["status"] == "pending_owner_approval" and first["repo"] == REPO
    # #272: the agent confirms once, with the server's own words for what the card starts
    assert first["confirm"] == f"Ready to start: {INTENT} on {REPO}?"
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
    """Invariants 4 and 7: the repo's own allowed_paths and preference scope still apply. A
    config saved before #205 naming the removed in_app target is passed over."""
    await db_conn.execute(
        "INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config) "
        "VALUES ('old', 'default', %s, %s, 'Old', %s::jsonb)",
        (OWNER, OWNER, json.dumps({"intent": "x", "repo": REPO, "execution_target": "in_app"})),
    )
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="mine", team_id="default", launched_by=OWNER, owner=OWNER, name="Mine",
        config=FactoryConfig(intent="Ship", repo=REPO.upper(), allowed_paths=["src/**"]),
    )
    res = await dispatch_run(
        db_conn, via="app", owner_user=OWNER, repo=REPO, intent=INTENT, lookup=_Lookup()
    )
    assert res["status"] == "pending_owner_approval"
    assert await _rows(
        db_conn, "SELECT factory_id, config_version FROM codaf.factories ORDER BY factory_id"
    ) == [("mine", 1), ("old", 1)]
    assert await _rows(db_conn, "SELECT factory_id, paths FROM codaf.tickets") == [
        ("mine", ["src/**"])
    ]


async def test_dispatch_run_never_rewrites_a_factory_it_did_not_find_for_the_repo(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Review: the repo's factory id may already name another owner's or another repo's row."""
    from codaf.developer.agent.tools import repo_factory_id

    other = FactoryConfig(intent="Theirs", repo="acme/other", allowed_paths=["docs/**"])
    await FactoryRepo(db_conn).upsert_factory(
        factory_id=repo_factory_id(REPO), team_id="default", launched_by="someone-else",
        owner="someone-else", name="Theirs", config=other,
    )
    res = await dispatch_run(
        db_conn, via="app", owner_user=OWNER, repo=REPO, intent=INTENT, lookup=_Lookup()
    )
    assert res["status"] == "factory_conflict"
    assert await _rows(db_conn, "SELECT config, config_version FROM codaf.factories") == [
        (other.model_dump(), 1)
    ]
    assert await _rows(db_conn, "SELECT * FROM codaf.tickets") == []


@pytest.mark.parametrize(
    ("repo", "lookup", "status"),
    [
        ("gitlab.com/acme/x", _Lookup(), "invalid_repo"),
        ("acme/.git", _Lookup(), "invalid_repo"),  # nothing is left without the suffix
        ("https://github.com/acme/.git", _Lookup(), "invalid_repo"),
        ("acme/.git.git", _Lookup(), "invalid_repo"),
        (REPO, _Lookup("not_found"), "repo_not_found"),
        (REPO, _Lookup("unavailable"), "repo_check_unavailable"),
    ],
)
async def test_dispatch_run_refuses_a_repo_it_cannot_find_and_records_nothing(
    db_conn: psycopg.AsyncConnection, repo: str, lookup: _Lookup, status: str
) -> None:
    res = await dispatch_run(
        db_conn, via="app", owner_user=OWNER, repo=repo, intent=INTENT, lookup=lookup
    )
    assert res["status"] == status
    assert lookup.asked == ([] if status == "invalid_repo" else [REPO])
    with pytest.raises(ValueError, match="intent"):
        await dispatch_run(
            db_conn, via="app", owner_user=OWNER, repo=REPO, intent="  ", lookup=_Lookup()
        )
    # Longer than the approval card shows in full: refused, not cut
    long_ask = await dispatch_run(
        db_conn, via="app", owner_user=OWNER, repo=REPO, intent="x" * 201, lookup=_Lookup()
    )
    assert long_ask["status"] == "intent_too_long"
    for table in ("factories", "tickets", "intake"):
        assert await _rows(db_conn, f"SELECT * FROM codaf.{table}") == []  # noqa: S608


# --- The proposal → approval → 6-check Gate path, with the run's own intent ---------------


async def test_an_approved_chat_proposal_runs_its_own_intent_through_the_gate_to_a_pr(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    rig = _Rig(tmp_path)
    rig.agent = _committing_agent(rig)
    res = await dispatch_run(
        db_conn, via="app",
        owner_user=PUB_OWNER, repo=PUB_REPO, intent=INTENT, lookup=_Lookup("found", "main")
    )
    app = _app(db_conn)

    # The owner reviews the run's own intent; a chat ticket links to no GitHub issue, and it is
    # approvable only through its proposal (no stray Ticket Approval card).
    [approval] = await _call(app, "GET", "/api/approvals")
    [proposed] = approval["proposal"]["runs"]
    assert (proposed["intent"], proposed["title"], proposed["issue_url"]) == (INTENT, INTENT, None)
    queue = (await _call(app, "GET", "/api/attention"))["items"]
    assert [i["kind"] for i in queue if i["kind"] in {"ticket", "proposed_run"}] == [
        "proposed_run"
    ]
    [card] = [i for i in queue if i["kind"] == "proposed_run"]
    assert (card["tickets"][0]["repo"], card["tickets"][0]["intent"]) == (PUB_REPO, INTENT)
    body = {
        "tickets": [
            {
                "issue_number": proposed["issue_number"],
                "expected_body_hash": proposed["body_hash"],
                "expected_paths": proposed["paths"],
                "expected_depends_on": proposed["depends_on"],
            }
        ]
    }
    approved = await _call(app, "POST", f"/api/proposals/{res['intake_id']}/approve", body)
    [launched] = approved["tickets"]
    assert launched["launch_status"] == "queued_for_gate"
    run_id = launched["run_id"]

    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _drive(worker)  # the Gate passes it, the Sandbox runs, the PR opens
    finally:
        await worker.stop()
    instructions = (tmp_path / "runs" / run_id / "bundle" / "instructions.md").read_text()
    assert f"## Approved Ticket Specification\n{INTENT}" in instructions
    pr = json.loads(rig.gh.bodies[f"/repos/{PUB_REPO}/pulls"])
    assert pr["title"] == INTENT and "Closes #" not in pr["body"]
    run = await _call(app, "GET", f"/api/floor/runs/{run_id}")
    assert (run["state"], run["intent"]) == ("in_review", INTENT)

    # A retry is the same run again: it keeps the intent it was approved with
    await db_conn.execute("UPDATE codaf.runs SET state = 'failed' WHERE run_id = %s", (run_id,))
    retried = await _call(app, "POST", f"/api/runs/{run_id}/retry")
    assert await _rows(
        db_conn, f"SELECT intent FROM codaf.runs WHERE run_id = '{retried['run_id']}'"  # noqa: S608
    ) == [(INTENT,)]
