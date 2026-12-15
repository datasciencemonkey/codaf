"""TDD tests for #97: trusted GitHub issue links on Attention Queue ticket cards."""

from __future__ import annotations

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.github.links import trusted_issue_url
from codaf.github.vault import GitHubTokenVault
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"


@pytest.mark.parametrize(
    ("repo", "host", "expected"),
    [
        ("org/repo", "github.com", "https://github.com/org/repo/issues/7"),
        ("Org-1/my.repo_2", "github.com", "https://github.com/Org-1/my.repo_2/issues/7"),
        ("org/repo", "https://github.com/", "https://github.com/org/repo/issues/7"),
        ("org/repo", "ghe.example.com", "https://ghe.example.com/org/repo/issues/7"),
        ("org/repo", "https://ghe.example.com", "https://ghe.example.com/org/repo/issues/7"),
        # Never anything but https on a bare host
        ("org/repo", "http://ghe.example.com", None),
        ("org/repo", "javascript:alert(1)", None),
        ("org/repo", "ghe.example.com/evil", None),
        ("org/repo", "user@ghe.example.com", None),
        ("org/repo", "", None),
        # The repo must be exactly owner/name
        ("", "github.com", None),
        (None, "github.com", None),
        ("org", "github.com", None),
        ("org/repo/extra", "github.com", None),
        ("evil.example/x/y", "github.com", None),
        ("https://evil.example/org/repo", "github.com", None),
        ("org/repo?x=1", "github.com", None),
        ("org/repo#frag", "github.com", None),
        ("../org/repo", "github.com", None),
        ("org/..", "github.com", None),
        ("org /repo", "github.com", None),
    ],
)
def test_trusted_issue_url_only_builds_https_links_from_owner_name(
    repo: str | None, host: str, expected: str | None
) -> None:
    assert trusted_issue_url(repo, 7, host=host) == expected


def test_trusted_issue_url_rejects_non_positive_issue_numbers() -> None:
    assert trusted_issue_url("org/repo", 0) is None
    assert trusted_issue_url("org/repo", -3) is None


async def _attention_tickets(
    db_conn: psycopg.AsyncConnection, *, vault: GitHubTokenVault | None = None
) -> dict[tuple[str, int], dict]:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    if vault is not None:
        app.state.github_vault = vault
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    headers = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        resp = await client.get("/api/attention", headers=headers)
    assert resp.status_code == 200
    return {
        (i["factory_id"], i["issue_number"]): i
        for i in resp.json()["items"]
        if i["kind"] == "ticket_approval"
    }


async def _seed(db_conn: psycopg.AsyncConnection) -> None:
    for factory_id, repo in (("good", "datasciencemonkey/codaf"), ("bad", "evil.example/a/b")):
        await db_conn.execute(
            """
            INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config)
            VALUES (%s, 't1', 'owner-42', 'owner-42', %s, %s::jsonb)
            """,
            (factory_id, factory_id, f'{{"intent": "x", "repo": "{repo}"}}'),
        )
    # The ticket body/title is attacker-influenced (GitHub issue text) and is NEVER the link source
    for factory_id, issue in (("good", 95), ("bad", 3), ("orphan", 4)):
        await db_conn.execute(
            """
            INSERT INTO codaf.tickets
              (factory_id, issue_number, team_id, launched_by, title, body_hash)
            VALUES (%s, %s, 't1', 'owner-42',
                    'See https://evil.example/phish for details', 'h')
            """,
            (factory_id, issue),
        )


async def test_attention_ticket_items_carry_issue_url_from_trusted_factory_repo(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed(db_conn)
    tickets = await _attention_tickets(db_conn)
    assert tickets[("good", 95)]["issue_url"] == (
        "https://github.com/datasciencemonkey/codaf/issues/95"
    )
    assert tickets[("bad", 3)]["issue_url"] is None
    assert tickets[("orphan", 4)]["issue_url"] is None
    # Existing ticket fields are untouched
    assert tickets[("good", 95)]["body_hash"] == "h"
    assert tickets[("good", 95)]["title"] == "See https://evil.example/phish for details"


async def test_attention_issue_url_respects_the_runtime_github_host(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed(db_conn)
    vault = GitHubTokenVault(client_id="Iv1.test", host="ghe.example.com")
    tickets = await _attention_tickets(db_conn, vault=vault)
    assert tickets[("good", 95)]["issue_url"] == (
        "https://ghe.example.com/datasciencemonkey/codaf/issues/95"
    )
