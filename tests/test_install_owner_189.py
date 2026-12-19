"""TDD (#189): runtime owner binding. The install is claimed once, by its creator, in the DB."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY

import httpx
import psycopg
import pytest
from databricks.sdk.errors import DatabricksError, NotFound, PermissionDenied

import codaf.runtime as runtime
from codaf.api.path_a_app import PATH_A_ROUTES, create_path_a_app
from codaf.app import create_main_app
from codaf.auth.install_owner import (
    CreatorLookup,
    CreatorLookupError,
    InstallOwnerBinding,
    apps_api_creator_lookup,
    normalize_identity,
)
from codaf.auth.middleware import (
    CLAIM_API_ROUTES,
    CLAIM_PAGE_ROUTES,
    issue_claim_csrf_token,
    issue_csrf_token,
)
from codaf.config import Settings, load_settings
from codaf.db.migrations import VERSIONED_MIGRATIONS, migration_block_owner
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore
from codaf.server import DualListenerServer
from test_app_and_route_audit import _iter_routes


async def test_install_owner_table_holds_at_most_one_normalised_row(
    db_conn: psycopg.AsyncConnection,
) -> None:
    assert {v: name for v, name, _ in VERSIONED_MIGRATIONS}[131] == "install_owner"
    assert migration_block_owner(131) == 3  # build-plan issue 3 (#189)
    insert = (
        "INSERT INTO codaf.install_owner (id, proxy_user, user_name, creator) "
        "VALUES (%s, %s, %s, %s)"
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute(insert, (2, "1@2", "a@b.com", "a@b.com"))
    # Stored identities are already trimmed and lowercased, so a comparison can never be fooled
    # by case or padding.
    for proxy, user in ((" 1@2", "a@b.com"), ("1@2", "A@b.com"), ("", "a@b.com"), ("1@2", "")):
        with pytest.raises(psycopg.errors.CheckViolation):
            await db_conn.execute(insert, (1, proxy, user, "a@b.com"))
    await db_conn.execute(insert, (1, "1@2", "a@b.com", "a@b.com"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db_conn.execute(insert, (1, "3@2", "a@b.com", "a@b.com"))


# --- The binding: who may claim, and the race ------------------------------------------------

CREATOR = "Sathish.G@Example.com"  # the Apps API `creator`, as the API returns it
WS_ID = "7474645105283837"


def _runtime_settings(**extra: str) -> Settings:
    return load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_APP_HOST": f"codaf-{WS_ID}.aws.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            **extra,
        }
    )


def _lookup(creator: str = CREATOR) -> CreatorLookup:
    async def lookup() -> str:
        return creator

    return lookup


async def _no_sleep(_seconds: float) -> None:
    return None


async def _boot(conn: psycopg.AsyncConnection, lookup: CreatorLookup | None = None):
    return await InstallOwnerBinding.boot(
        _runtime_settings(), db=conn, creator_lookup=lookup or _lookup(), sleep=_no_sleep
    )


def test_normalize_identity_trims_and_lowercases_and_refuses_non_strings() -> None:
    assert normalize_identity("  Sathish.G@Example.COM\t") == "sathish.g@example.com"
    assert normalize_identity(None) == ""
    assert normalize_identity(42) == ""


async def test_concurrent_claims_have_exactly_one_winner_decided_by_the_database(
    pg_dsn: str, db_conn: psycopg.AsyncConnection
) -> None:
    # Twelve app instances (a redeploy overlap), each with its own connection and no shared
    # memory, claim at the same moment with different proxy ids for the creator.
    conns = [await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) for _ in range(12)]
    try:
        bindings = [await _boot(c) for c in conns]
        assert {b.state for b in bindings} == {"unclaimed"}
        results = await asyncio.gather(
            *(
                b.claim(forwarded_user=f"{100 + i}@{WS_ID}", verified_sub=CREATOR)
                for i, b in enumerate(bindings)
            )
        )
    finally:
        for c in conns:
            await c.close()
    outcomes = [r.outcome for r in results]
    assert outcomes.count("claimed") == 1, outcomes
    assert set(outcomes) == {"claimed", "not_your_install"}
    winner = outcomes.index("claimed")
    cur = await db_conn.execute("SELECT proxy_user, user_name, creator FROM codaf.install_owner")
    assert await cur.fetchall() == [(f"{100 + winner}@{WS_ID}", CREATOR.lower(), CREATOR)]
    # Every loser now knows the owner too, and it is the winner, not itself
    for i, b in enumerate(bindings):
        owner = await b.owner()
        assert owner is not None and owner.proxy_user == f"{100 + winner}@{WS_ID}", i


async def test_only_the_creator_can_claim(
    db_conn: psycopg.AsyncConnection, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="codaf.audit")
    binding = await _boot(db_conn)
    proxy = f"5584783103064141@{WS_ID}"
    refused = [
        # A different workspace user, verified
        (proxy, "mallory@example.com"),
        # The creator's username in the header but someone else's verified token
        (CREATOR, "mallory@example.com"),
        # A verified creator token, but the header names someone else by username
        ("mallory@example.com", CREATOR),
        # A proxy id from another workspace
        ("5584783103064141@999", CREATOR),
        # No verified identity: a header proves nothing on its own, in either form
        (proxy, None),
        (CREATOR, None),
        # Behind the Apps proxy (workspace id known) the header is always a proxy id, so a
        # username-form header is refused even with the matching token: it could pin a fake id
        (CREATOR, CREATOR),
        # Non-ASCII look-alikes are refused before they reach the database
        (proxy, CREATOR.replace("a", "\u0430", 1)),
        # Not an identity at all
        ("", CREATOR),
        ("creator@example.com@123", CREATOR),
    ]
    for forwarded, sub in refused:
        result = await binding.claim(forwarded_user=forwarded, verified_sub=sub)
        assert result.outcome == "not_your_install", (forwarded, sub)
    assert await binding.owner() is None
    cur = await db_conn.execute("SELECT count(*) FROM codaf.install_owner")
    assert (await cur.fetchone()) == (0,)

    # The creator, whatever the case and padding, with the proxy id form
    won = await binding.claim(forwarded_user=f" {proxy} ", verified_sub="  sathish.g@EXAMPLE.com")
    assert won.outcome == "claimed"
    audit = [json.loads(r.getMessage()) for r in caplog.records if r.name == "codaf.audit"]
    assert [(a["audit_event"], a["actor"]) for a in audit] == [
        *[("install_claim_refused", ANY)] * len(refused),
        ("install_claimed", CREATOR.lower()),
    ]
    owner = await binding.owner()
    assert owner is not None
    assert (owner.proxy_user, owner.user_name, owner.source) == (proxy, CREATOR.lower(), "claim")
    assert binding.workspace_user == CREATOR
    # Claiming again from the same identity is a no-op; anyone else is still refused
    again = await binding.claim(forwarded_user=proxy, verified_sub=CREATOR)
    assert again.outcome == "already_yours"
    late = await binding.claim(forwarded_user=f"1@{WS_ID}", verified_sub=CREATOR)
    assert late.outcome == "not_your_install"


async def test_outside_apps_a_username_form_header_claims_only_with_the_matching_token(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # No workspace id (not running behind the Apps proxy, e.g. local or a test server): the
    # header may be the userName itself, but it must equal the verified sub.
    settings = load_settings({"CODAF_DEV_MODE": "false", "CODAF_APP_HOST": "127.0.0.1:8000"})
    binding = await InstallOwnerBinding.boot(settings, db=db_conn, creator_lookup=_lookup())
    for forwarded, sub in ((CREATOR, None), ("someone@else.com", CREATOR)):
        assert (await binding.claim(forwarded_user=forwarded, verified_sub=sub)).outcome == (
            "not_your_install"
        )
    result = await binding.claim(forwarded_user=CREATOR.upper(), verified_sub=CREATOR)
    assert result.outcome == "claimed"
    owner = await binding.owner()
    assert owner is not None and owner.proxy_user == owner.user_name == CREATOR.lower()


async def test_a_claim_made_by_another_instance_is_picked_up_before_any_request(
    pg_dsn: str, db_conn: psycopg.AsyncConnection
) -> None:
    stale = await _boot(db_conn)
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as other_conn:
        other = await _boot(other_conn)
        assert (await other.claim(forwarded_user=f"7@{WS_ID}", verified_sub=CREATOR)).outcome == (
            "claimed"
        )
    owner = await stale.owner()
    assert owner is not None and owner.proxy_user == f"7@{WS_ID}"
    # And a restart loads the row without asking the Apps API again
    async def no_lookup() -> str:
        raise AssertionError("a claimed install never calls the Apps API")

    rebooted = await _boot(db_conn, no_lookup)
    assert rebooted.state == "claimed" and rebooted.workspace_user == CREATOR


async def test_apps_api_failure_fails_closed_with_an_admin_readable_reason(
    db_conn: psycopg.AsyncConnection,
) -> None:
    calls = 0

    async def broken() -> str:
        nonlocal calls
        calls += 1
        raise CreatorLookupError("The Apps API answered 403 PERMISSION_DENIED.")

    async def flaky() -> str:
        if calls < 5:
            await broken()
        return CREATOR

    binding = await _boot(db_conn, broken)
    assert calls == 3  # boot retries a transient failure twice
    assert (await _boot(db_conn, flaky)).state == "unclaimed"
    assert binding.state == "unavailable"
    assert binding.unavailable_reason is not None
    assert "403 PERMISSION_DENIED" in binding.unavailable_reason
    assert "CODAF_OWNER_USER" in binding.unavailable_reason
    result = await binding.claim(forwarded_user=f"1@{WS_ID}", verified_sub=CREATOR)
    assert result.outcome == "unavailable"
    assert await binding.owner() is None
    cur = await db_conn.execute("SELECT count(*) FROM codaf.install_owner")
    assert (await cur.fetchone()) == (0,)


async def test_a_creator_nobody_can_sign_in_as_is_unavailable(
    db_conn: psycopg.AsyncConnection,
) -> None:
    for creator, words in (("", "no creator"), ("8ec8d4fe-66d5-4d91-a816-8cf36232e68a", "service")):
        binding = await _boot(db_conn, _lookup(creator))
        assert binding.state == "unavailable", creator
        assert words in (binding.unavailable_reason or ""), binding.unavailable_reason


async def test_configured_owner_wins_and_cannot_be_claimed_over(
    db_conn: psycopg.AsyncConnection,
) -> None:
    async def no_lookup() -> str:
        raise AssertionError("a configured owner never calls the Apps API")

    settings = _runtime_settings(CODAF_OWNER_USER="42", CODAF_JWKS_SUBJECT="Owner@Example.com")
    binding = await InstallOwnerBinding.boot(settings, db=db_conn, creator_lookup=no_lookup)
    owner = await binding.owner()
    assert binding.state == "config"
    assert owner is not None
    assert (owner.proxy_user, owner.user_name) == ("42", "Owner@Example.com")
    assert owner.matches_subject(" owner@EXAMPLE.com") and not owner.matches_subject("other")
    assert binding.workspace_user == "Owner@Example.com"
    result = await binding.claim(forwarded_user=f"1@{WS_ID}", verified_sub=CREATOR)
    assert result.outcome == "owner_fixed"
    cur = await db_conn.execute("SELECT count(*) FROM codaf.install_owner")
    assert (await cur.fetchone()) == (0,)


def test_without_a_database_a_runtime_install_can_never_be_claimed() -> None:
    binding = InstallOwnerBinding.from_settings(_runtime_settings())
    assert binding.state == "unavailable"
    assert "database" in (binding.unavailable_reason or "")


async def test_apps_api_lookup_reads_the_creator_and_names_failures_without_their_text() -> None:
    asked: list[str] = []
    outcome: list[object] = [SimpleNamespace(creator=CREATOR)]

    class _Apps:
        def get(self, *, name: str) -> object:
            asked.append(name)
            if isinstance(outcome[0], Exception):
                raise outcome[0]
            return outcome[0]

    env = {"DATABRICKS_APP_NAME": "codaf-x"}
    lookup = apps_api_creator_lookup(env, client_factory=lambda: SimpleNamespace(apps=_Apps()))
    assert await lookup() == CREATOR and asked == ["codaf-x"]
    for exc, words in (
        (PermissionDenied("LEAKY-BODY"), "403 PERMISSION_DENIED"),
        (NotFound("LEAKY-BODY"), "404 NOT_FOUND"),
        (DatabricksError("LEAKY-BODY", error_code="TEMPORARILY_UNAVAILABLE"), "UNAVAILABLE"),
        (RuntimeError("LEAKY-BODY"), "RuntimeError"),
    ):
        outcome[0] = exc
        with pytest.raises(CreatorLookupError) as err:
            await lookup()
        assert words in err.value.reason and "LEAKY" not in err.value.reason
        assert "codaf-x" in err.value.reason

    with pytest.raises(CreatorLookupError, match="DATABRICKS_APP_NAME"):
        await apps_api_creator_lookup({})()
    with pytest.raises(CreatorLookupError, match="DATABRICKS_CLIENT_ID"):
        await apps_api_creator_lookup(env)()


# --- Over HTTP: nothing before the claim, the claim screen, Path A ---------------------------

APP = f"https://codaf-{WS_ID}.aws.databricksapps.com"
CREATOR_PROXY = f"5584783103064141@{WS_ID}"


async def _claims_for(token: str) -> dict[str, object] | None:
    """The fake JWKS verifier: `tok:<sub>` is a verified token for <sub>; anything else fails."""
    return {"sub": token[4:]} if token.startswith("tok:") else None


def _as(user: str, sub: str | None = None, **extra: str) -> dict[str, str]:
    headers = {"X-Forwarded-User": user, "Origin": APP, **extra}
    if sub is not None:
        headers["X-Forwarded-Access-Token"] = f"tok:{sub}"
    return headers


@contextlib.asynccontextmanager
async def _apps(binding: InstallOwnerBinding, **extra: str):
    settings = _runtime_settings(
        CODAF_CSRF_SECRET="csrf-secret-189", CODAF_ALLOW_IN_MEMORY_WEBAUTHN="true", **extra
    )
    main = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
        jwks_verifier=_claims_for,
        install_owner=binding,
    )
    path_a = create_path_a_app(settings, broker=FakeCredentialBroker(), install_owner=binding)
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main, client=("203.0.113.5", 4444)), base_url=APP
        ) as client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=path_a), base_url="http://path-a.local"
        ) as local,
    ):
        yield main, client, local


async def test_before_the_claim_every_route_but_health_and_the_claim_screen_is_403(
    db_conn: psycopg.AsyncConnection,
) -> None:
    binding = await _boot(db_conn)
    async with _apps(binding) as (main, client, local):
        open_routes = {
            ("GET", "/api/health"),
            ("GET", "/api/health/ready"),
            *CLAIM_PAGE_ROUTES,
            *CLAIM_API_ROUTES,
        }
        checked = 0
        for path, methods in _iter_routes(main.routes):
            concrete = re.sub(r"\{[^}]+\}", "x1", path).replace(":path", "")
            for method in methods - {"HEAD"}:
                if (method, path) in open_routes:
                    continue
                # Even the creator, verified, with a valid owner CSRF token for its own id
                csrf = issue_csrf_token("csrf-secret-189", CREATOR_PROXY)
                resp = await client.request(
                    method, concrete, headers=_as(CREATOR_PROXY, CREATOR, **{"X-CoDAF-CSRF": csrf})
                )
                assert resp.status_code == 403, (method, path, resp.status_code)
                checked += 1
        assert checked > 50
        # The SPA entry answers 403 too, with the claim screen as its body
        root = await client.get("/", headers=_as(CREATOR_PROXY, CREATOR))
        assert root.status_code == 403 and "text/html" in root.headers["content-type"]
        assert '<script src="/claim/claim.js"' in root.text
        assert (await client.get("/api/health")).status_code == 200
        for method, path in CLAIM_PAGE_ROUTES:
            assert (await client.request(method, path)).status_code == 200, path
        # Path A (the loopback socket) is closed too
        for method, path in PATH_A_ROUTES:
            concrete = path.replace("{run_id}", "r1")
            body = {"factory_id": "f", "prompt": "p", "query": "q", "issues": [1]}
            resp = await local.request(method, concrete, json=body if method == "POST" else None)
            assert resp.status_code == 403, (method, path, resp.status_code)


async def test_the_creator_claims_over_http_and_only_the_owner_gets_in_afterwards(
    db_conn: psycopg.AsyncConnection,
) -> None:
    binding = await _boot(db_conn)
    mallory = f"999@{WS_ID}"
    async with _apps(binding) as (_main, client, local):
        # A visitor who is not the creator sees who is, and gets no claim token
        status = (await client.get("/api/install/status", headers=_as(mallory, "m@x.com"))).json()
        assert status["state"] == "not_your_install" and status["csrf_token"] is None
        assert status["creator"] == CREATOR
        # The creator gets one, scoped to the claim (not an owner CSRF token)
        mine = await client.get("/api/install/status", headers=_as(CREATOR_PROXY, CREATOR))
        token = mine.json()["csrf_token"]
        assert mine.json()["state"] == "claimable" and mine.json()["you"] == CREATOR.lower()
        assert token != issue_csrf_token("csrf-secret-189", CREATOR_PROXY)
        assert token == issue_claim_csrf_token("csrf-secret-189", CREATOR_PROXY)

        claim = "/api/install/claim"
        csrf = {"X-CoDAF-CSRF": token}
        # CSRF, Origin and a verified token are all still required
        assert (await client.post(claim, headers=_as(CREATOR_PROXY, CREATOR))).status_code == 403
        bad_origin = {**_as(CREATOR_PROXY, CREATOR, **csrf), "Origin": "https://evil.example"}
        assert (await client.post(claim, headers=bad_origin)).status_code == 403
        assert (await client.post(claim, headers=_as(CREATOR_PROXY, None, **csrf))).status_code == (
            403
        )
        # Someone else, with their own valid claim token
        theirs = {"X-CoDAF-CSRF": issue_claim_csrf_token("csrf-secret-189", mallory)}
        refused = await client.post(claim, headers=_as(mallory, "m@x.com", **theirs))
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "not_your_install"
        # A spoofed header naming the creator's proxy id, with someone else's verified token
        spoofed = await client.post(claim, headers=_as(CREATOR_PROXY, "m@x.com", **csrf))
        assert spoofed.status_code == 403
        assert await binding.owner() is None

        won = await client.post(claim, headers=_as(CREATOR_PROXY, CREATOR, **csrf))
        assert won.status_code == 200 and won.json()["state"] == "yours"

        me = await client.get("/api/me", headers=_as(CREATOR_PROXY, CREATOR))
        assert me.status_code == 200 and me.json()["owner_user"] == CREATOR_PROXY
        for headers in (
            _as(mallory, "m@x.com"),  # another user
            _as(CREATOR_PROXY, "m@x.com"),  # the owner's proxy id spoofed with another token
            _as(mallory, CREATOR),  # the owner's token replayed under another proxy id
            _as(CREATOR_PROXY, None),  # no token at all
        ):
            assert (await client.get("/api/me", headers=headers)).status_code == 403, headers
        after = await client.get("/api/install/status", headers=_as(mallory, "m@x.com"))
        assert after.json()["state"] == "not_your_install"
        assert after.json()["owner"] == CREATOR.lower()
        assert (await client.get("/", headers=_as(mallory, "m@x.com"))).status_code == 403

        # Path A now acts for the bound owner
        factories = await local.get("/path-a/factories")
        assert factories.status_code == 200 and factories.json()["principal"] == "loopback_cli"


async def test_claim_api_reports_an_unclaimable_install_and_a_fixed_owner(
    db_conn: psycopg.AsyncConnection,
) -> None:
    async def broken() -> str:
        raise CreatorLookupError("The Apps API answered 403 PERMISSION_DENIED.")

    async with _apps(await _boot(db_conn, broken)) as (_main, client, _local):
        status = (await client.get("/api/install/status", headers=_as(CREATOR_PROXY, CREATOR)))
        assert status.json()["state"] == "unavailable"
        assert "PERMISSION_DENIED" in status.json()["reason"]
        headers = _as(
            CREATOR_PROXY,
            CREATOR,
            **{"X-CoDAF-CSRF": issue_claim_csrf_token("csrf-secret-189", CREATOR_PROXY)},
        )
        resp = await client.post("/api/install/claim", headers=headers)
        assert resp.status_code == 503 and resp.json()["error"]["code"] == "unavailable"

    fixed = InstallOwnerBinding.from_settings(_runtime_settings(CODAF_OWNER_USER="42"))
    async with _apps(fixed, CODAF_OWNER_USER="42") as (_main, client, _local):
        mine = (await client.get("/api/install/status", headers=_as("42", "42"))).json()
        assert mine["state"] == "yours" and mine["csrf_token"] is None
        token = issue_claim_csrf_token("csrf-secret-189", "42")
        headers = _as("42", "42", **{"X-CoDAF-CSRF": token})
        resp = await client.post("/api/install/claim", headers=headers)
        assert resp.status_code == 409 and resp.json()["error"]["code"] == "owner_fixed"


async def test_boot_binds_the_runtime_and_sandbox_runs_to_the_creator(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The creator is the only possible owner, so run folders live under their workspace user."""
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
    settings = _runtime_settings(CODAF_PATH_A_SOCKET=str(tmp_path / "s" / "a.sock"))
    async with runtime.bootstrap_runtime(
        settings,
        dsn=pg_dsn,
        workspace_host="https://ws.example.com",
        cred_key="v1:test-key-189",
        creator_lookup=_lookup(),
    ) as rt:
        assert rt.install_owner.state == "unclaimed"
        assert rt.worker._target_resolver("sandbox", {})._owner == CREATOR
        server = DualListenerServer(
            settings=settings, webauthn_store=rt.webauthn_store, install_owner=rt.install_owner
        )
        assert server.main_app.state.install_owner is rt.install_owner
