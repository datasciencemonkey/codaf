"""TDD tests for GitHub TicketService (mirror sync, LLM drafting) and auto-registered router."""

from __future__ import annotations

import json

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.github.client import GitHubClient
from codaf.github.service import TicketService
from codaf.github.vault import GitHubTokenVault
from codaf.llm.client import MockLLMClient
from codaf.memory.preferences import PreferenceStore
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"


async def test_mirror_sync_github_wins_and_draft_never_writes_github(
    db_conn: psycopg.AsyncConnection,
) -> None:
    gh_writes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            gh_writes.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/issues") and request.method == "GET":
            return httpx.Response(
                200,
                json=[
                    {
                        "number": 7,
                        "title": "GitHub Authoritative Title",
                        "body": (
                            "## Goal\nReal goal\n\n"
                            "## Declared Paths\n`backend/a.py`\n\n"
                            "Depends on: #1\n"
                        ),
                        "state": "open",
                    }
                ],
            )
        return httpx.Response(404)

    vault = GitHubTokenVault(client_id="Iv1.test", transport=httpx.MockTransport(handler))
    vault.set_token_for_testing("gho_mem_tok")
    gh = GitHubClient(vault, transport=httpx.MockTransport(handler))

    # Pre-seed stale mirror row -> GitHub MUST win on sync without forging approved_by
    await db_conn.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash, depends_on, paths)
        VALUES ('f1', 7, 't1', 'u1', 'Stale Local Title', 'oldhash', '{}', '{}')
        """
    )

    llm = MockLLMClient(
        responses=[
            json.dumps(
                [
                    {
                        "title": "Add widget",
                        "goal": "Implement widget safely.",
                        "acceptance_criteria": ["Widget passes tests"],
                        "declared_paths": ["backend/widget.py"],
                        "depends_on": [7],
                    }
                ]
            )
        ]
    )
    svc = TicketService(conn=db_conn, gh=gh, llm=llm, prefs=PreferenceStore(db_conn))

    synced = await svc.sync_factory_tickets(
        factory_id="f1",
        repo="o/r",
        team_id="t1",
        launched_by="u1",
    )
    assert len(synced) == 1
    assert synced[0]["title"] == "GitHub Authoritative Title"
    assert synced[0]["depends_on"] == [1]
    assert synced[0]["paths"] == ["backend/a.py"]
    assert synced[0]["approved_by"] is None

    # Draft tickets NEVER writes to GitHub before human approval
    drafts = await svc.draft_tickets(
        owner="u1",
        factory_id="f1",
        factory_intent="Build CoDAF",
        user_request="Add a widget",
    )
    assert len(drafts) == 1
    assert drafts[0]["title"] == "Add widget"
    assert "## Declared Paths" in drafts[0]["body"]
    assert gh_writes == []


async def test_github_api_router_auth_status_and_draft_endpoint(
    db_conn: psycopg.AsyncConnection,
) -> None:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.github_vault = GitHubTokenVault(client_id="Iv1.test")
    app.state.llm_client = MockLLMClient(
        responses=[
            json.dumps(
                [
                    {
                        "title": "Draft #1",
                        "goal": "Test draft preview",
                        "acceptance_criteria": ["Works"],
                        "declared_paths": ["backend/"],
                        "depends_on": [],
                    }
                ]
            )
        ]
    )

    assert "github" in app.state.mounted_routers

    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": csrf,
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        st = await client.get("/api/github/auth/status", headers=headers)
        assert st.status_code == 200
        assert st.json()["authenticated"] is False

        dr = await client.post(
            "/api/tickets/draft",
            json={
                "factory_id": "f1",
                "factory_intent": "Build CoDAF",
                "request": "Add feature X",
            },
            headers=headers,
        )
        assert dr.status_code == 200
        assert len(dr.json()["drafts"]) == 1
        assert dr.json()["drafts"][0]["title"] == "Draft #1"
