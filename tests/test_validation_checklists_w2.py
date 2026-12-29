"""The checklist loader's rules, and what the four shipped checklists must hold (#370)."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

import pytest
from pydantic import ValidationError

from codaf.validation import package
from codaf.validation.checklist import (
    CHECKLIST_DIR,
    TRACKS,
    Checklist,
    current_version,
    load_checklist,
    load_ref,
)
from codaf.validation.readable import Terms

ITEM = {
    "id": "connected.telemetry", "title": "t", "why": "w", "must_pass": True, "who": "app",
    "proof": [["repo", "log"]], "applies_when": ["uses_sql"], "ask": "a", "question": "q",
    "source_url": "https://isvpartners.databricks.com/docs/page",
}
GOOD = {
    "id": "connected_isv", "version": 1, "status": "draft", "source_checked_on": "2026-12-27",
    "items": [ITEM], "facts": [{"id": "uses_sql", "question": "Does it run SQL?"}],
}


def _with(item: dict[str, Any] | None = None, **top: Any) -> dict[str, Any]:
    raw = copy.deepcopy(GOOD) | top
    if item is not None:
        raw["items"][0] |= item
    return raw


REFUSED: dict[str, dict[str, Any]] = {
    "unknown top key": _with(extra=1),
    "unknown item key": _with({"weight": 3}),
    "unknown track": _with(id="other"),
    "unknown status": _with(status="final"),
    "no items": _with(items=[]),
    "duplicate item": _with(items=[ITEM, ITEM]),
    "duplicate fact": _with(facts=GOOD["facts"] * 2),
    "unknown fact": _with({"applies_when": ["uses_api"]}),
    "unknown source": _with({"proof": [["chat"]]}),
    "partner is not proof": _with({"proof": [["log", "partner"]]}),
    "unknown who": _with({"who": "agent"}),
    "code alone on a must-pass item": _with({"proof": [["demo"], ["repo"]]}),
    "code twice is still code alone": _with({"proof": [["repo", "repo"]]}),
    "empty group": _with({"proof": [["log"], []]}),
    "app without proof": _with({"proof": []}),
    "partner_proof without proof": _with({"who": "partner_proof", "proof": []}),
    "partner_confirms with proof": _with({"who": "partner_confirms", "must_pass": False}),
    "partner_confirms as must-pass": _with({"who": "partner_confirms", "proof": []}),
    "databricks as must-pass": _with({"who": "databricks", "proof": []}),
    "blank text": _with({"ask": " "}),
    "a colon would break the observation key": _with({"id": "a:b"}),
    "a page outside the framework": _with({"source_url": "https://example.com/docs/page"}),
    "a string for a flag": _with({"must_pass": "yes"}),
}


def test_the_loader_refuses_every_broken_checklist() -> None:
    accepted = []
    for name, raw in REFUSED.items():
        try:
            Checklist.model_validate_json(json.dumps(raw))
        except ValidationError:
            continue
        accepted.append(name)
    assert accepted == []
    # What it takes: the same file, a note, and code alone on an item that is not must-pass
    Checklist.model_validate_json(json.dumps(GOOD))
    Checklist.model_validate_json(
        json.dumps(_with({"note": "n", "must_pass": False, "proof": [["repo"]]}))
    )


def test_load_returns_the_file_with_its_hash_and_refuses_an_unknown_one() -> None:
    assert {t: current_version(t) for t in TRACKS} == {**dict.fromkeys(TRACKS, 1), "mcpm": 2}
    for track in TRACKS:
        checklist, sha256 = load_checklist(track, 1)
        assert (checklist.id, checklist.version, checklist.status) == (track, 1, "draft")
        assert checklist.ref == f"{track}@1"
        raw = (CHECKLIST_DIR / f"{track}.v1.json").read_bytes()
        assert sha256 == hashlib.sha256(raw).hexdigest()
    for track, version in (("other", 1), ("../checklist", 1), ("mcpm", 99)):
        with pytest.raises(LookupError):
            load_checklist(track, version)


@pytest.mark.parametrize("ref", [
    "mcpm", "mcpm@", "mcpm@draft", "mcpm@-1", "mcpm@1.0", "mcpm@1@2", "mcpm@" + "9" * 5000, "",
], ids=lambda ref: ref[:12])
def test_a_name_without_a_version_number_is_no_checklist(ref: str) -> None:
    """The one refusal its callers know. The pages of such a package then show ids (#503)."""
    with pytest.raises(LookupError):
        load_ref(ref)
    assert package._terms({"checklist": {"id": ref, "sha256": ""}}) == Terms()


# What each public guide requires, by the item that covers it. Read on 2026-12-27.
REQUIRED: dict[str, set[str]] = {
    "connected_isv": {
        "connected.telemetry.sql", "connected.telemetry.api", "connected.telemetry.lakebase",
        "connected.telemetry.format", "connected.telemetry.set_by_product",
        "connected.oauth.u2m", "connected.oauth.m2m",
        "connected.uc.namespace", "connected.uc.least_privilege", "connected.uc.staging",
        "connected.uc.managed_tables", "connected.uc.metadata", "connected.named_connector",
        "connected.genie.attribution", "connected.genie.links", "connected.genie.branding",
        "connected.genie_mcp", "connected.genie_mcp.per_user", "connected.guided_setup",
        "connected.public_apis", "connected.docs",
    },
    "built_on": {
        "built_on.core_platform", "built_on.deployment_model", "built_on.tenant_isolation",
        "built_on.unity_catalog", "built_on.auth.backend", "built_on.auth.users",
        "built_on.auth.no_pat", "built_on.cost_tags", "built_on.consumption_split",
        "built_on.genie.attribution", "built_on.genie.branding", "built_on.genie_mcp",
        "built_on.workspace_details",
    },
    "delta_sharing": {
        "delta_sharing.test_share", "delta_sharing.recipient", "delta_sharing.grant",
        "delta_sharing.guided_setup", "delta_sharing.privileges",
        "delta_sharing.share_validated", "delta_sharing.cleanup",
    },
    "mcpm": {
        "mcpm.server_auth", "mcpm.connection", "mcpm.playground", "mcpm.hosted_model",
        "mcpm.short_description", "mcpm.tools_list", "mcpm.value", "mcpm.review",
        "mcpm.allowlist", "mcpm.listing.documentation", "mcpm.listing.privacy",
        "mcpm.listing.install",
    },
}


def test_the_four_checklists_cover_their_guide_without_needing_code() -> None:
    facts: dict[str, str] = {}
    for track in TRACKS:
        checklist, _ = load_checklist(track, current_version(track))
        items = {i.id: i for i in checklist.items}
        assert REQUIRED[track] <= set(items), track
        prefix = {"connected_isv": "connected"}.get(track, track)
        assert all(i.startswith(f"{prefix}.") for i in items)
        for asset in ("demo", "diagram"):
            item = items[f"{prefix}.{asset}"]
            assert (item.who, item.must_pass, item.proof) == ("partner_proof", True, ((asset,),))
            assert not item.applies_when
        # Every fact is used, and one asked in two checklists is the same question (facts are
        # copied when a validation changes track).
        used = {f for i in items.values() for f in i.applies_when}
        assert {f.id for f in checklist.facts} == used
        for fact in checklist.facts:
            assert facts.setdefault(fact.id, fact.question) == fact.question
        # Without the repo source every must-pass item can still be proved
        assert all(
            set(group) - {"repo"} for i in items.values() if i.must_pass for group in i.proof
        )


def test_the_mcp_tools_list_includes_the_planned_tools() -> None:
    item = next(i for i in load_checklist("mcpm", 2)[0].items if i.id == "mcpm.tools_list")
    assert "planned" in item.question and "plan" in item.ask
    assert item.proof == (("document",),)  # code cannot show what is only planned


def test_mcpm_2_asks_for_a_live_demo_only_when_the_partner_engineer_does() -> None:
    """The owner's rule (#438): the recorded demo is always needed. Validations keep mcpm@1."""
    old, new = (load_checklist("mcpm", v)[0] for v in (1, 2))
    review = next(i for i in new.items if i.id == "mcpm.review")
    said = f"{review.title} {review.ask} {review.question}"
    assert "a live demo only if your partner engineer asks for one" in said
    assert "30 minute" not in said and said.count("live") == 1
    assert next(i for i in new.items if i.id == "mcpm.demo").must_pass
    # Nothing else changed
    assert [i for i in new.items if i != review] == [i for i in old.items if i.id != review.id]
    assert new.facts == old.facts
