"""TDD tests for #95: browser "Sync GitHub Issues" route summary and clean error surfacing."""

from __future__ import annotations

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.github.parser import compute_ticket_hash
from codaf.github.vault import GitHubTokenVault
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"

_ISSUES = [
    {"number": 95, "title": "Finish delivery loop", "body": "## Goal\nShip it\n"},
    {"number": 96, "title": "Live refresh", "body": "## Goal\nPoll\n"},
    {"number": 97, "title": "Informed approvals", "body": "## Goal\nLinks\n"},
    {"number": 98, "title": "A PR, not an issue", "body": "", "pull_request": {"url": "x"}},
]


def _github(status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/org/repo/issues" and status == 200:
            return httpx.Response(200, json=_ISSUES)
        return httpx.Response(status, json={"message": "Not Found"})

    return httpx.MockTransport(handler)


async def _client(
    db_conn: psycopg.AsyncConnection, vault: GitHubTokenVault, transport: httpx.MockTransport
) -> tuple[httpx.AsyncClient, dict]:
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f1",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="Factory 1",
        config=FactoryConfig(intent="Ship CoDAF", repo="org/repo"),
    )
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.github_vault = vault
    app.state.github_transport = transport
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    headers = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    )
    return client, headers


async def test_sync_reports_open_issue_count_repo_and_how_many_need_approval(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vault = GitHubTokenVault(client_id="Iv1.test")
    vault.set_token_for_testing("gho_mem_tok")
    client, headers = await _client(db_conn, vault, _github())
    # #95 is already approved for exactly the body GitHub still returns -> no re-approval needed
    approved_hash = compute_ticket_hash("Finish delivery loop", "## Goal\nShip it\n")
    await db_conn.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash,
           approved_by, approved_body_hash)
        VALUES ('f1', 95, 't1', 'owner-42', 'Finish delivery loop', %s, 'owner-42', %s)
        """,
        (approved_hash, approved_hash),
    )
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["factory_id"] == "f1"
        assert data["repo"] == "org/repo"
        assert data["synced"] == 3
        assert data["needs_approval"] == 2
        by_issue = {t["issue_number"]: t for t in data["tickets"]}
        assert by_issue[95]["needs_approval"] is False
        assert by_issue[96]["needs_approval"] is True

        att = await client.get("/api/attention", headers=headers)
        pending = sorted(
            i["issue_number"] for i in att.json()["items"] if i["kind"] == "ticket_approval"
        )
        assert pending == [96, 97]


async def test_sync_surfaces_signed_out_and_github_errors_cleanly(
    db_conn: psycopg.AsyncConnection,
) -> None:
    signed_out = GitHubTokenVault(client_id="Iv1.test")
    client, headers = await _client(db_conn, signed_out, _github())
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
        assert resp.status_code == 401
        assert "Connect GitHub in Settings" in resp.json()["detail"]

        missing = await client.post("/api/github/factories/nope/sync", headers=headers)
        assert missing.status_code == 404

    vault = GitHubTokenVault(client_id="Iv1.test")
    vault.set_token_for_testing("gho_mem_tok")
    client, headers = await _client(db_conn, vault, _github(status=404))
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
        assert resp.status_code == 502
        assert resp.json()["detail"] == "GitHub API error (404): Not Found"
