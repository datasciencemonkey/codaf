"""TDD (#189): runtime owner binding. The install is claimed once, by its creator, in the DB."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import psycopg
import pytest
from databricks.sdk.errors import DatabricksError, NotFound, PermissionDenied

from codaf.auth.install_owner import (
    CreatorLookup,
    CreatorLookupError,
    InstallOwnerBinding,
    apps_api_creator_lookup,
    normalize_identity,
)
from codaf.config import Settings, load_settings
from codaf.db.migrations import VERSIONED_MIGRATIONS, migration_block_owner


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


async def test_only_the_creator_can_claim(db_conn: psycopg.AsyncConnection) -> None:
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
        # No verified identity: a proxy id proves nothing on its own
        (proxy, None),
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
    owner = await binding.owner()
    assert owner is not None
    assert (owner.proxy_user, owner.user_name, owner.source) == (proxy, CREATOR.lower(), "claim")
    assert binding.workspace_user == CREATOR
    # Claiming again from the same identity is a no-op; anyone else is still refused
    again = await binding.claim(forwarded_user=proxy, verified_sub=CREATOR)
    assert again.outcome == "already_yours"
    late = await binding.claim(forwarded_user=f"1@{WS_ID}", verified_sub=CREATOR)
    assert late.outcome == "not_your_install"


async def test_username_form_header_claims_without_a_verifier_only_when_it_is_the_creator(
    db_conn: psycopg.AsyncConnection,
) -> None:
    binding = await _boot(db_conn)
    assert (await binding.claim(forwarded_user="someone@else.com", verified_sub=None)).outcome == (
        "not_your_install"
    )
    result = await binding.claim(forwarded_user=CREATOR.upper(), verified_sub=None)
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
    assert (owner.proxy_user, owner.user_name) == ("42", "owner@example.com")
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
