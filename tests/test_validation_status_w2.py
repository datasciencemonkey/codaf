"""Status, score and can_send (#370): one table for every rule in ``validation/status.py``."""

from __future__ import annotations

import dataclasses
from typing import Any

from codaf.validation.checklist import Item
from codaf.validation.status import (
    Basis,
    ItemResult,
    Observation,
    can_send,
    evaluate,
    score,
)

COMMIT, OLD = "c" * 40, "d" * 40
UA = "Acme_Sync"


def _item(proof: Any = (("repo", "log"),), **change: Any) -> Item:
    return Item(**{
        "id": "i", "title": "t", "why": "w", "must_pass": True, "who": "app", "proof": proof,
        "ask": "a", "question": "q", "source_url": "https://isvpartners.databricks.com/docs/p",
        **change,
    })


def _obs(*rows: tuple[Any, ...]) -> list[Observation]:
    """(source, subject, observation[, user_agent]) in the order they were stored."""
    return [
        Observation(
            observation_id=n, item_id="i", source=row[0], subject=row[1], observation=row[2],
            evidence={"user_agent": row[3] if len(row) > 3 else UA},
        )
        for n, row in enumerate(rows, 1)
    ]


CLAIM = ("partner", "partner", "supports")
CONFIRMS = {"who": "partner_confirms", "must_pass": False}
AND = (("document",), ("repo",))  # code alone in a group: never a must-pass item
W1, W2 = "2026-12-01/2026-12-15", "2026-12-10/2026-12-24"

# name, item, what was stored (oldest first), status
CASES: list[tuple[str, Item, list[Observation], str]] = [
    # The ten rows, in order
    ("a listed fact is false", _item(applies_when=("no", "yes")),
     _obs(("repo", COMMIT, "contradicts")), "not_applicable"),
    ("an unanswered fact counts as true", _item(applies_when=("unanswered",)), [], "open"),
    ("databricks does it", _item((), who="databricks", must_pass=False),
     _obs(CLAIM), "databricks"),
    ("two sources disagree", _item(),
     _obs(("repo", COMMIT, "supports"), ("log", W1, "contradicts")), "conflict"),
    ("contradicted", _item(), _obs(("repo", COMMIT, "contradicts")), "failed"),
    ("a claim does not turn a failure into a conflict", _item(),
     _obs(("repo", COMMIT, "contradicts"), CLAIM), "failed"),
    ("verified", _item(), _obs(("log", W1, "supports")), "verified"),
    ("one of two groups", _item(AND, must_pass=False),
     _obs(("document", "f1", "supports")), "partly"),
    ("supported by something no group names", _item(), _obs(("demo", "f1", "supports")), "shown"),
    ("only claimed", _item(AND, must_pass=False), _obs(CLAIM), "claimed"),
    ("a claim on an item the partner confirms", _item((), **CONFIRMS), _obs(CLAIM), "claimed"),
    ("looked at, not found", _item(), _obs(("repo", COMMIT, "not_found")), "unclear"),
    ("nothing yet", _item(), [], "open"),
    # Which observations count
    ("both groups", _item(AND, must_pass=False),
     _obs(("document", "f1", "supports"), ("repo", COMMIT, "supports")), "verified"),
    ("unusable never counts", _item(), _obs(("repo", COMMIT, "unusable")), "open"),
    ("an unusable retry does not hide the answer before it", _item(),
     _obs(("repo", COMMIT, "supports"), ("repo", COMMIT, "unusable")), "verified"),
    ("the newest answer about one subject", _item(),
     _obs(("repo", COMMIT, "contradicts"), ("repo", COMMIT, "supports")), "verified"),
    ("two clips disagree", _item((("demo",),)),
     _obs(("demo", "f1", "supports"), ("demo", "f2", "contradicts")), "conflict"),
    ("a newer clip never replaces an older one", _item((("demo",),)),
     _obs(("demo", "f1", "contradicts"), ("demo", "f2", "not_found")), "failed"),
    ("a removed clip stops counting", _item((("demo",),)),
     _obs(("demo", "f1", "supports"), ("demo", "removed", "contradicts")), "verified"),
    ("only the current commit", _item(),
     _obs(("repo", COMMIT, "supports"), ("repo", OLD, "contradicts")), "verified"),
    ("a later clean window clears an earlier failure", _item(),
     _obs(("log", W1, "contradicts"), ("log", W2, "supports")), "verified"),
    ("logs of another User-Agent", _item(), _obs(("log", W1, "supports", "Other")), "open"),
    ("newer logs of another User-Agent hide nothing", _item(),
     _obs(("log", W1, "supports"), ("log", W2, "contradicts", "Other")), "verified"),
    ("another item's answer", _item(id="other"), _obs(("repo", COMMIT, "supports")), "open"),
]


def test_every_status_rule() -> None:
    basis = Basis(
        facts={"yes": True, "no": False}, checked_files=frozenset({"f1", "f2"}),
        commit_sha=COMMIT, user_agent_product=UA,
    )
    got = {name: evaluate([item], obs, basis)[0].status for name, item, obs, _ in CASES}
    assert got == {name: status for name, _, _, status in CASES}
    # With no commit resolved and no User-Agent set, neither source has a current subject
    empty = Basis(facts={}, checked_files=frozenset(), commit_sha=None, user_agent_product=None)
    stored = _obs(("repo", COMMIT, "supports"), ("log", W1, "supports"))
    assert evaluate([_item()], stored, empty)[0].status == "open"


def _results(*rows: tuple[str, bool]) -> list[ItemResult]:
    return [ItemResult(_item(must_pass=must), status, ()) for status, must in rows]


def test_score_weighs_must_pass_items_and_rounds_down() -> None:
    table: list[tuple[list[ItemResult], int]] = [
        ([], 0),
        (_results(("not_applicable", True)), 0),
        (_results(("verified", True), ("open", False)), 75),
        (_results(("partly", True), ("open", False)), 37),  # 37.5
        (_results(("verified", True), ("not_applicable", True), ("databricks", False)), 100),
        # 29/50: 100 * 0.58 is 57.99... in floating point
        (_results(*[("verified", False)] * 29, *[("open", False)] * 21), 58),
        *((_results((s, True), ("verified", False)), 25)
          for s in ("conflict", "failed", "shown", "claimed", "unclear", "open")),
    ]
    assert [score(results) for results, _ in table] == [want for _, want in table]
    # Items the partner confirms never count, whatever their status
    confirms = [ItemResult(_item((), **CONFIRMS), s, ()) for s in ("claimed", "open", "shown")]
    assert score([*confirms, *_results(("verified", True))]) == 100


def test_can_send_names_everything_that_is_missing() -> None:
    ready: dict[str, Any] = {
        "checked_kinds": {"demo", "diagram"}, "track_confirmed": True,
        "expectations_confirmed": True,
    }
    passing = _results(("verified", True), ("verified", True), ("open", True), ("failed", False))
    assert score(passing) == 60
    assert can_send(passing, **ready) == (True, [])
    below = _results(*[("verified", False)] * 59, *[("open", False)] * 41)
    assert (score(below), can_send(below, **ready)) == (59, (False, ["score_too_low"]))
    high = [("verified", True)] * 9
    assert can_send(_results(*high, ("failed", True)), **ready) == (False, ["must_pass_failed"])
    assert can_send(_results(*high, ("conflict", True)), **ready) == (
        False, ["must_pass_conflict"],
    )
    nothing = can_send(
        [], checked_kinds={"other"}, track_confirmed=False, expectations_confirmed=False
    )
    assert nothing == (False, [
        "track_not_confirmed", "expectations_not_confirmed", "no_demo", "no_diagram",
        "score_too_low",
    ])


def test_missing_groups_say_what_is_still_worth_checking() -> None:
    basis = Basis({}, frozenset({"f1"}), COMMIT, UA)
    met = _obs(("document", "f1", "supports"))
    assert evaluate([_item(AND, must_pass=False)], met, basis)[0].unmet == (("repo",),)


def test_an_item_that_applies_only_by_assumption_needs_the_answer_and_never_fails_a_send() -> None:
    """#455: what the app assumed is no evidence against the partner."""
    basis = Basis({"yes": True, "no": False}, frozenset({"f1", "f2"}), COMMIT, UA)
    item = _item((("demo",),), applies_when=("yes", "asked", "asked_too"))
    against = _obs(("demo", "f1", "contradicts"))
    ready: dict[str, Any] = {
        "checked_kinds": {"demo", "diagram"}, "track_confirmed": True,
        "expectations_confirmed": True,
    }
    high = _results(*[("verified", True)] * 9)

    def stops(facts: dict[str, bool], obs: list[Observation]) -> tuple[Any, ...]:
        (result,) = evaluate([item], obs, dataclasses.replace(basis, facts=facts))
        return result.status, result.unanswered, can_send([*high, result], **ready)[1]

    some, both = {"yes": True, "asked": True}, _obs(("demo", "f1", "supports"),
                                                    ("demo", "f2", "contradicts"))
    assert stops({"yes": True}, against) == (
        "failed", ("asked", "asked_too"), ["question_unanswered"])
    assert stops(some, both) == ("conflict", ("asked_too",), ["question_unanswered"])
    # Answered: today's rules, and a no needs no other answer
    assert stops({**some, "asked_too": True}, against) == ("failed", (), ["must_pass_failed"])
    assert stops({**some, "asked_too": True}, both) == ("conflict", (), ["must_pass_conflict"])
    assert stops({"asked": False}, against) == ("not_applicable", (), [])
    # Unanswered, it still counts in the score. One that is only not shown yet stops nothing
    assert stops({}, []) == ("open", ("yes", "asked", "asked_too"), [])
    unknown = evaluate([item], [], dataclasses.replace(basis, facts={}))
    assert score([*high, *unknown]) == 90
    # One the partner knows applies still fails the send, beside one that waits for an answer
    two = [*high, *evaluate([item], against, dataclasses.replace(basis, facts={})),
           *_results(("failed", True))]
    assert can_send(two, **ready)[1] == ["must_pass_failed", "question_unanswered"]
