"""TDD tests for anti-injection PreferenceStore on real Postgres 16.2."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from codaf.memory.preferences import PreferenceError, PreferenceStore, estimate_tokens


async def test_preference_rejects_non_owner_browser_and_overlength_value(
    db_conn: psycopg.AsyncConnection,
) -> None:
    store = PreferenceStore(db_conn)

    with pytest.raises(PreferenceError, match="owner_browser"):
        await store.suggest_quarantined(
            principal="loopback_cli",
            team_id="t1",
            owner="u1",
            factory_id="f1",
            pref_key="tone",
            value_text="be brief",
            raw_signal="/prefer be brief",
            source_type="human_prefer",
        )

    with pytest.raises(PreferenceError, match="200"):
        await store.suggest_quarantined(
            principal="owner_browser",
            team_id="t1",
            owner="u1",
            factory_id="f1",
            pref_key="tone",
            value_text="x" * 201,
            raw_signal="too long",
            source_type="human_prefer",
        )


async def test_quarantine_coexistence_atomic_supersede_and_global_promotion(
    db_conn: psycopg.AsyncConnection,
) -> None:
    store = PreferenceStore(db_conn)

    # 1. Suggest v1 at factory scope -> starts quarantined, NOT injected into prompt
    p1 = await store.suggest_quarantined(
        principal="owner_browser",
        team_id="t1",
        owner="u1",
        factory_id="f1",
        pref_key="test_style",
        value_text="Always write pytest async tests",
        raw_signal="use pytest async",
        source_type="human_prefer",
    )
    assert p1["status"] == "quarantined"
    assert p1["scope"] == "factory"
    assert await store.format_prompt_context(owner="u1", factory_id="f1") == ""

    # 2. Activate v1 -> now appears in prompt
    act1 = await store.activate(pref_id=p1["pref_id"], owner="u1", principal="owner_browser")
    assert act1["status"] == "active"
    ctx = await store.format_prompt_context(owner="u1", factory_id="f1")
    assert "Always write pytest async tests" in ctx

    # 3. Suggest v2 for SAME key -> coexists cleanly in quarantined state!
    p2 = await store.suggest_quarantined(
        principal="owner_browser",
        team_id="t1",
        owner="u1",
        factory_id="f1",
        pref_key="test_style",
        value_text="Prefer pgserver over sqlite",
        raw_signal="no sqlite shims",
        source_type="llm_suggested",
    )
    assert p2["status"] == "quarantined"

    # 4. Activate v2 -> atomically supersedes v1
    await store.activate(pref_id=p2["pref_id"], owner="u1", principal="owner_browser")
    ctx2 = await store.format_prompt_context(owner="u1", factory_id="f1")
    assert "Prefer pgserver over sqlite" in ctx2
    assert "Always write pytest async tests" not in ctx2

    # 5. Promote v2 to global -> visible to factory f2; colliding global supersedes cleanly
    glob = await store.promote_to_global(
        pref_id=p2["pref_id"],
        owner="u1",
        principal="owner_browser",
    )
    assert glob["scope"] == "global"
    assert glob["factory_id"] is None
    assert "Prefer pgserver over sqlite" in await store.format_prompt_context(
        owner="u1", factory_id="f2"
    )

    # 6. Factory f2 defines its own test_style -> factory > global precedence!
    p3 = await store.suggest_quarantined(
        principal="owner_browser",
        team_id="t1",
        owner="u1",
        factory_id="f2",
        pref_key="test_style",
        value_text="Use vitest for f2",
        raw_signal="vitest only in f2",
        source_type="human_prefer",
    )
    await store.activate(pref_id=p3["pref_id"], owner="u1", principal="owner_browser")
    ctx_f2 = await store.format_prompt_context(owner="u1", factory_id="f2")
    assert "Use vitest for f2" in ctx_f2
    assert "Prefer pgserver over sqlite" not in ctx_f2


async def test_preference_ttl_expiry_and_800_token_budget_preserves_factory_first(
    db_conn: psycopg.AsyncConnection,
) -> None:
    store = PreferenceStore(db_conn)

    # Expired preference must never appear
    exp = await store.suggest_quarantined(
        principal="owner_browser",
        team_id="t1",
        owner="u1",
        factory_id="f1",
        pref_key="expired_key",
        value_text="stale rule",
        raw_signal="old",
        source_type="human_prefer",
        expires_at=datetime.now(UTC) - timedelta(hours=1),
    )
    await store.activate(pref_id=exp["pref_id"], owner="u1", principal="owner_browser")
    assert "stale rule" not in await store.format_prompt_context(owner="u1", factory_id="f1")

    # Fill 25 active global entries (~50 tokens each = ~1250 tokens > 800 budget)
    for i in range(25):
        p = await store.suggest_quarantined(
            principal="owner_browser",
            team_id="t1",
            owner="u1",
            factory_id="f_seed",
            pref_key=f"gkey_{i:02d}",
            value_text=f"Global preference number {i:02d} " + ("detail " * 20),
            raw_signal=f"raw {i}",
            source_type="human_prefer",
        )
        await store.activate(pref_id=p["pref_id"], owner="u1", principal="owner_browser")
        await store.promote_to_global(pref_id=p["pref_id"], owner="u1", principal="owner_browser")

    # Add 1 active factory entry on f1 -> MUST survive 800-token truncation!
    fp = await store.suggest_quarantined(
        principal="owner_browser",
        team_id="t1",
        owner="u1",
        factory_id="f1",
        pref_key="factory_priority",
        value_text="FACTORY_MUST_SURVIVE_BUDGET",
        raw_signal="keep me",
        source_type="human_prefer",
    )
    await store.activate(pref_id=fp["pref_id"], owner="u1", principal="owner_browser")

    rendered = await store.format_prompt_context(owner="u1", factory_id="f1", max_tokens=800)
    assert "FACTORY_MUST_SURVIVE_BUDGET" in rendered
    assert estimate_tokens(rendered) <= 800


def test_token_estimate_never_undercounts_non_ascii() -> None:
    """#182 review: cl100k_base is byte-level BPE, so a non-ASCII byte is at most one token.
    ~4 letters/digits/spaces per token; ASCII punctuation, emoji and CJK count one per byte."""
    assert estimate_tokens("abcd" * 50) == 50
    assert estimate_tokens("!@#$" * 25) == 100
    assert estimate_tokens("\U0001f600" * 200) == 800  # 4 UTF-8 bytes each
    assert estimate_tokens("漢" * 10 + "abcd") == 31  # 3 bytes each, plus one ASCII token
