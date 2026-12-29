"""The bookkeeping of the interview (#568): whose words count for a yes or a no, what goes on the
list of "your app does not do these things", what is asked next, and when the talk is over."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from codaf.validation.checklist import current_version, load_checklist
from codaf.validation.interview import (
    Answer,
    Asked,
    Draft,
    Given,
    Heard,
    Talk,
    take,
)

CONNECTED = load_checklist("connected_isv", current_version("connected_isv"))[0]
AT = "2026-12-29T10:00:00+00:00"


def _talk(*messages: str, asked: tuple[str, ...] = (), draft: Draft | None = None) -> Talk:
    """Turns t0, t1, ... With ``asked``: what the agent asked just before the last message."""
    heard = tuple(Heard(f"t{i}", text) for i, text in enumerate(messages))
    questions = (Asked(heard[-2].turn_id, asked),) if asked else ()
    return Talk(draft or Draft(track="connected_isv", description="Acme"), heard, questions)


def _point(**changes: Any) -> dict[str, Any]:
    return {
        "point_id": "p1", "state": "proposed", "source": "demo", "file_id": "f1", "start_s": 80.0,
        "title": "Genie answers a question", "detail": "The answer shows in the product.",
        "evidence_text": None, "clip_withdrawn": False, **changes,
    }


def _take(
    talk: Talk, fact: str, value: Any, quote: str, *, point_id: str | None = None,
    points: tuple[dict[str, Any], ...] = (),
) -> tuple[Draft, str | None]:
    """The new draft, and why the answer was refused."""
    draft, refused = take(
        talk, [Given(fact, value, quote, point_id)], points=points,
        turn_id=talk.heard[-1].turn_id, at=AT)
    assert len(refused) <= 1
    return draft, refused[0].code if refused else None


GENIE = ("uses_genie",)


@pytest.mark.parametrize(
    ("message", "quote", "asked", "code"),
    [
        ("We never use Genie.", "We never use Genie", (), None),
        ("It loads data every hour.", "We never use Genie", (), "not_said"),
        ("We do not know.", "No", GENIE, "not_said"),  # not inside another word
        ("Anything.", " ", GENIE, "not_said"),
        ("No, we run hourly.", "No, we run hourly", (), "not_about_this"),
        ("No, we run hourly.", "No, we run hourly", ("is_bi",), "not_about_this"),
        ("We use Genie.", "We use Genie", (), "not_about_this"),  # that is no "no"
        ("Yes, we do.", "Yes, we do", GENIE, "not_about_this"),
        ("SQL and APIs, no Genie.", "SQL and APIs, no Genie", ("uses_genie", "uses_sql"), None),
        ("No.", "No.", GENIE, None),
        ("SQL? Yes. Genie? No.", "Genie? No.", (), None),
        ("Nope, only dashboards", "Nope", GENIE, None),
        ("No, but we use SQL.", "No", GENIE, None),
        ("No, except for admins.", "No, except for admins", GENIE, "only_maybe"),
        ("No, except for admins.", "No", GENIE, "only_maybe"),  # the rest of the sentence counts
        ("No. Except for admins.", "No.", GENIE, "only_maybe"),
        ("No, but admins can.", "No", GENIE, "only_maybe"),
        ("We don't use Genie\nyet.", "We don't use Genie", (), "only_maybe"),
        ("I don't know.", "I don't know", GENIE, "only_maybe"),
    ],
)
def test_a_no_needs_the_partners_words_about_this(
    message: str, quote: str, asked: tuple[str, ...], code: str | None
) -> None:
    draft, refused = _take(_talk("Hello.", message, asked=asked), "uses_genie", "no", quote)
    assert refused == code
    if code is None:
        assert draft.answers["uses_genie"] == Answer(
            "no", "said", quote.strip(), None, None, AT)
        assert "uses_genie" not in draft.hints
    else:  # it is asked, or stays open
        assert "uses_genie" not in draft.answers
        assert draft.hints["uses_genie"] == ("" if code == "not_said" else quote)


def test_a_no_to_one_of_several_is_none_for_the_one_they_do() -> None:
    talk = _talk("Hello.", "SQL and APIs, no Genie.", asked=("uses_genie", "uses_sql"))
    assert _take(talk, "uses_sql", "no", "SQL and APIs, no Genie")[1] == "not_about_this"


def test_only_the_question_just_before_makes_a_bare_no_an_answer() -> None:
    talk = _talk("Hello.", "It runs hourly.", "No.", asked=("is_bi",))
    older = replace(talk, asked=(Asked("t0", GENIE), *talk.asked))
    assert _take(older, "uses_genie", "no", "No.")[1] == "not_about_this"
    # What the agent asks after this message is not what the message answered
    same_turn = replace(talk, asked=(*talk.asked, Asked("t2", GENIE)))
    assert _take(same_turn, "uses_genie", "no", "No.")[1] == "not_about_this"
    # The agent forgot to note its last question
    assert _take(replace(talk, asked=(Asked("t0", GENIE),)), "uses_genie", "no", "No.")[1]


@pytest.mark.parametrize(
    ("message", "asked", "code"),
    [
        ("People see Genie answers.", (), None),
        ("Yes.", GENIE, None),
        ("Yes, except for guests.", GENIE, None),
        ("We might add Genie.", (), "only_maybe"),
        ("We use SQL, not Genie.", (), "only_maybe"),
        ("No.", GENIE, "only_maybe"),
        ("I don't know.", GENIE, "only_maybe"),
    ],
)
def test_a_yes_is_no_half_no(message: str, asked: tuple[str, ...], code: str | None) -> None:
    draft, refused = _take(_talk("Hello.", message, asked=asked), "uses_genie", "yes", message)
    assert refused == code
    assert ("uses_genie" in draft.answers) is (code is None)


def test_with_no_person_signed_in_is_a_yes_to_running_alone() -> None:
    said = "It connects with no person signed in"
    assert _take(_talk(said), "runs_unattended", "yes", said)[1] is None


@pytest.mark.parametrize(
    "quote",
    ["we “never” use Genie", 'We  "never"\nuse genie.', "WE \"NEVER\" USE\u00a0GENIE",
     "'We \"never\" use Genie'"],
)
def test_a_quote_is_found_with_other_marks_and_line_breaks(quote: str) -> None:
    talk = _talk("Hourly.\nWe \"never\"\n  use Genie.\nIt’s SQL.")
    assert _take(talk, "uses_genie", "no", quote)[1] is None


def test_the_newest_message_with_the_words_decides() -> None:
    talk = _talk("We never use Genie.", "Sorry: we never use Genie, except for admins.")
    assert _take(talk, "uses_genie", "no", "We never use Genie")[1] == "only_maybe"
    # A message that came after this turn is for the next one
    draft, refused = take(
        talk, [Given("uses_genie", "no", "We never use Genie", None)], points=(), turn_id="t0",
        at=AT)
    assert not refused and draft.answers["uses_genie"].value == "no"


def test_what_the_agent_wrote_is_no_source_and_what_the_partner_wrote_is() -> None:
    """The draft's description is the agent's own text: it could quote itself."""
    written = "Acme never uses Genie."
    talk = _talk("Hello.", draft=Draft(description=written))
    assert _take(talk, "uses_genie", "no", written)[1] == "not_said"
    draft, _ = _take(replace(talk, described=written), "uses_genie", "no", written)
    assert draft.answers["uses_genie"].source == "description"


@pytest.mark.parametrize(
    ("value", "changes", "kept"),
    [
        ("yes", {}, True),
        ("yes", {"source": "partner", "file_id": None, "clip_withdrawn": None}, True),
        ("no", {}, False),
        ("yes", {"state": "dismissed"}, False),
        ("yes", {"clip_withdrawn": True}, False),
        ("yes", {"point_id": "another"}, False),
        ("yes", {"title": "Genie answers a question is not shown"}, False),
    ],
)
def test_the_demo_can_say_yes_and_never_no(value: str, changes: Any, kept: bool) -> None:
    point = _point(**changes)
    draft, refused = _take(
        _talk("Hello."), "uses_genie", value, "Genie answers a question", point_id="p1",
        points=(point,))
    assert (refused is None) is kept
    if kept:
        assert draft.answers["uses_genie"] == Answer(
            "yes", "demo", "Genie answers a question", point["file_id"], 80.0, AT)


def test_i_do_not_know_is_an_answer_and_a_later_answer_wins() -> None:
    talk = _talk("Hello.", "I don't know.", asked=GENIE)
    draft, refused = _take(talk, "uses_genie", "unsure", "I don't know")
    assert refused is None and draft.answers["uses_genie"].value == "unclear"
    later = _talk("Hello.", "Ah, it shows Genie answers.", draft=draft)
    assert _take(later, "uses_genie", "yes", "it shows Genie answers")[0].answers[
        "uses_genie"].value == "yes"


@pytest.mark.parametrize(
    ("before", "message", "value", "after"),
    [
        ("no", "Well, maybe Genie later.", "yes", None),  # the no does not stand any more
        ("yes", "No Genie, except for admins.", "no", "yes"),
        ("no", "Hello.", "yes", "no"),  # words that nobody said change nothing
    ],
)
def test_a_refused_answer_can_open_a_no_again(
    before: Any, message: str, value: str, after: str | None
) -> None:
    earlier = Answer(before, "said", "earlier", None, None, AT)
    talk = _talk("Hello.", message, draft=Draft(answers={"uses_genie": earlier}))
    quote = "It shows Genie" if message == "Hello." else message
    draft, refused = _take(talk, "uses_genie", value, quote)
    assert refused
    assert getattr(draft.answers.get("uses_genie"), "value", None) == after


def test_a_token_is_in_no_quote() -> None:
    token = "dapi" + "0123456789abcdef" * 2
    said = f"It shows Genie answers with {token} as the key."
    draft, refused = _take(_talk(said), "uses_genie", "yes", said)
    assert refused is None
    assert draft.answers["uses_genie"].quote == (
        "It shows Genie answers with [a password or token was removed] as the key.")


def test_one_bad_answer_does_not_stop_the_others() -> None:
    talk = _talk("It shows Genie answers. We never use Lakebase.")
    draft, refused = take(
        talk,
        [Given("made_up", "yes", "It shows Genie answers", None),
         Given("is_bi", "yes", "It shows charts", None),
         Given("uses_genie", "yes", "It shows Genie answers", None),
         Given("uses_lakebase", "no", "We never use Lakebase", None)],
        points=(), turn_id="t0", at=AT)
    assert [(r.fact_id, r.code) for r in refused] == [
        ("made_up", "unknown"), ("is_bi", "not_said")]
    assert {f: a.value for f, a in draft.answers.items()} == {
        "uses_genie": "yes", "uses_lakebase": "no"}
    assert set(draft.hints) == {"is_bi"}  # nobody can ask about "made_up"
