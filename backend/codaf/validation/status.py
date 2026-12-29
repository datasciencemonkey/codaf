"""An item's status and a validation's score, from stored observations. Pure functions.

No reader, tool or route sets a status: it is always computed here. The score is a guide to how
complete the evidence is, never a verdict and no gate; the Databricks partner engineer decides.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from codaf.validation.checklist import Item

Status = Literal[
    "not_applicable", "databricks", "conflict", "failed", "verified", "partly", "shown",
    "claimed", "unclear", "open",
]
PASS_SCORE = 60
FILE_SOURCES = frozenset({"demo", "diagram", "document"})
_HALF_CREDITS: dict[Status, int] = {"verified": 2, "partly": 1}
_WORD_HALF_CREDITS = 1


@dataclass(frozen=True, slots=True)
class Observation:
    observation_id: int  # stored order: a higher id is newer
    item_id: str
    source: str
    subject: str
    observation: str
    evidence: Mapping[str, Any]

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> Observation:
        """From a stored row."""
        return cls(**{name: row[name] for name in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Basis:
    """What the observations are judged against now: an answer about anything else is stale."""

    facts: Mapping[str, bool]
    checked_files: frozenset[str]
    commit_sha: str | None
    user_agent_product: str | None
    # False: the newest commit was not looked up yet, and ``commit_sha`` is the last one that was
    # read (``record._commit_in_use``)
    commit_is_known: bool = True


@dataclass(frozen=True, slots=True)
class ItemResult:
    item: Item
    status: Status
    # The proof groups nothing supports yet
    unmet: tuple[tuple[str, ...], ...]
    # The questions nobody answered that decide whether it applies at all. While there is one, the
    # item is here by assumption, and what speaks against it is not held against the partner (#455)
    unanswered: tuple[str, ...] = ()
    # The partner says that the product does this. The status stays what the app saw (#567)
    by_word: bool = False


@dataclass(frozen=True, slots=True)
class Score:
    """0 to 100 in two parts: what is shown, and what the partner's word adds to it."""

    shown: int
    by_word: int

    @property
    def total(self) -> int:
        return self.shown + self.by_word


def applies(item: Item, facts: Mapping[str, bool]) -> bool:
    """An unanswered fact counts as true, so an item is never silently dropped."""
    return all(facts.get(fact, True) for fact in item.applies_when)


def _is_current(obs: Observation, basis: Basis) -> bool:
    if obs.observation == "unusable":
        return False
    if obs.source in FILE_SOURCES:
        return obs.subject in basis.checked_files
    if obs.source == "repo":
        return obs.subject == basis.commit_sha
    if obs.source == "log":
        # The OpenSharing checks look at names a person chose, so they carry no User-Agent
        searched_for = obs.evidence.get("user_agent")
        return searched_for is None or searched_for == basis.user_agent_product
    return True


def counting(observations: Iterable[Observation], basis: Basis) -> list[Observation]:
    """The answers that count: per item and source, the newest current one about each subject. The
    one place that decides it, for the status, the page, the agent, the runner and the package.

    A log answer replaces the one before it whatever its window, so a later clean check clears an
    earlier failure. A file never replaces another file.
    """
    newest: dict[tuple[str, str, str], Observation] = {}
    for obs in sorted(observations, key=lambda o: o.observation_id):
        if _is_current(obs, basis):
            newest[obs.item_id, obs.source, "" if obs.source == "log" else obs.subject] = obs
    # The partner went back to this code, and its newest commit is not known. What the check itself
    # had found against an item stands, but an old yes proves nothing about a newer commit (#552)
    return [
        obs for obs in newest.values()
        if basis.commit_is_known or obs.source != "repo" or obs.observation == "contradicts"
        or obs.evidence.get("from_check")
    ]


def _answers(observations: Iterable[Observation], basis: Basis) -> dict[str, dict[str, set[str]]]:
    """Per item, what each source says."""
    answers: dict[str, dict[str, set[str]]] = {}
    for obs in counting(observations, basis):
        answers.setdefault(obs.item_id, {}).setdefault(obs.source, set()).add(obs.observation)
    return answers


def _status(
    item: Item, says: Mapping[str, set[str]], unmet: Collection[Any], basis: Basis
) -> Status:
    """The first row of the table that matches."""
    if not applies(item, basis.facts):
        return "not_applicable"
    if item.who == "databricks":
        return "databricks"
    supporting = {source for source, said in says.items() if "supports" in said}
    shown = bool(supporting - {"partner"})
    if any("contradicts" in said for said in says.values()):
        return "conflict" if shown else "failed"
    if item.proof and not unmet:
        return "verified"
    if len(unmet) < len(item.proof):
        return "partly"
    if shown:
        return "shown"
    if "partner" in supporting:
        return "claimed"
    if any("not_found" in said for said in says.values()):
        return "unclear"
    return "open"


def evaluate(
    items: Sequence[Item], observations: Iterable[Observation], basis: Basis
) -> list[ItemResult]:
    answers = _answers(observations, basis)
    results = []
    for item in items:
        says = answers.get(item.id, {})
        supporting = {source for source, said in says.items() if "supports" in said}
        unmet = tuple(group for group in item.proof if not supporting & set(group))
        status = _status(item, says, unmet, basis)
        unanswered = () if status == "not_applicable" else tuple(
            fact for fact in item.applies_when if fact not in basis.facts
        )
        by_word = "partner" in supporting and status not in ("not_applicable", "databricks")
        results.append(ItemResult(item, status, unmet, unanswered, by_word))
    return results


def score(results: Iterable[ItemResult]) -> Score:
    """Must-pass items weigh three times the others. An item has the larger of two credits: what
    is shown, or half for the partner's word, whatever the app found. The whole is rounded down
    once, and the word has the rest, so the two parts always add up."""
    shown = earned = possible = 0
    for r in results:
        if r.status in ("not_applicable", "databricks") or r.item.who == "partner_confirms":
            continue
        weight = 3 if r.item.must_pass else 1
        seen = _HALF_CREDITS.get(r.status, 0)
        shown += weight * seen
        earned += weight * max(seen, _WORD_HALF_CREDITS if r.by_word else 0)
        possible += weight * 2
    if not possible:
        return Score(0, 0)
    return Score(100 * shown // possible, 100 * earned // possible - 100 * shown // possible)


def can_send(
    results: Sequence[ItemResult],
    *,
    checked_kinds: Collection[str],
    track_confirmed: bool,
    expectations_confirmed: bool,
    points_answered: bool = True,
) -> tuple[bool, list[str]]:
    """Whether the package may be sent, and a code for everything that stops it.

    Evidence against an item that applies only by assumption is no failure: the answer to its
    question is what is missing.
    """
    must_pass = {r.status for r in results if r.item.must_pass and not r.unanswered}
    stops = {
        "track_not_confirmed": not track_confirmed,
        "expectations_not_confirmed": not expectations_confirmed,
        "no_demo": "demo" not in checked_kinds,
        "no_diagram": "diagram" not in checked_kinds,
        "points_not_confirmed": not points_answered,
        "must_pass_failed": "failed" in must_pass,
        "must_pass_conflict": "conflict" in must_pass,
        "question_unanswered": any(
            r.item.must_pass and r.unanswered and r.status in ("failed", "conflict")
            for r in results
        ),
        "score_too_low": score(results).shown < PASS_SCORE,
    }
    codes = [code for code, stopped in stops.items() if stopped]
    return not codes, codes
