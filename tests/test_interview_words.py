"""The fixed words of the interview (#568): what each question is called in a list, which words
hint at it, and which sentences say no or only maybe."""

from __future__ import annotations

from collections import Counter

import pytest

from codaf.validation import interview_words as words
from codaf.validation.checklist import TRACKS, current_version, load_checklist

CURRENT = [load_checklist(track, current_version(track))[0] for track in TRACKS]
QUESTIONS = {fact.id: fact.question for checklist in CURRENT for fact in checklist.facts}


def test_every_question_has_words_hints_and_one_group() -> None:
    """A question that a new checklist brings fails here until it has all three."""
    assert set(words.LIST_WORDS) == set(QUESTIONS)
    assert len(set(words.LIST_WORDS.values())) == len(QUESTIONS)
    grouped = Counter(fact for facts in words.LIST_GROUPS.values() for fact in facts)
    assert grouped == Counter(list(QUESTIONS))
    for fact, question in QUESTIONS.items():
        assert words.hint_in(fact, words.LIST_WORDS[fact]), f"{fact}: its line in the list"
        assert words.hint_in(fact, question), f"{fact}: its question"
    linked = {*words.FOLLOWS_NO, *words.FOLLOWS_NO.values(), *words.FOLLOWS_YES}
    linked |= {*words.FOLLOWS_YES.values(), *(f for group in words.ONE_OF for f in group)}
    assert linked <= set(QUESTIONS)


@pytest.mark.parametrize(
    ("fact", "text"),
    [
        ("uses_sql", "It sends queries to a serverless warehouse."),
        ("uses_api", "We call the REST endpoints."),
        ("has_users", "Admins set it up with OAuth."),
        ("runs_unattended", "We sync CRM data every hour."),
        ("touches_data", "We sync CRM data into Delta."),
        ("writes_data", "We sync CRM data into Delta tables."),
        ("stages_files", "The files land in a volume first."),
        ("uses_genie", "Ask Ge\u200bnie, or\nGENIE spaces"),
        ("is_agent", "A copilot for finance teams."),
        ("is_bi", "It has a dashboard."),
        ("is_reverse_etl", "Segments go from Databricks to the CRM."),
        ("is_orchestrator", "It kicks off a workflow."),
        ("is_data_privacy", "We mask card numbers."),
    ],
)
def test_a_passing_word_is_a_hint(fact: str, text: str) -> None:
    """Wider than what the page takes as a yes: a hint only means that it is asked."""
    assert words.hint_in(fact, text)


@pytest.mark.parametrize(
    ("fact", "text"),
    [
        ("is_agent", "The User-Agent is AcmeSync/1.0."),
        ("uses_api", "Partners paste an API key."),
        ("has_connector_list", "It uses the Databricks SQL connector."),
        ("uses_genie", "An ingenieur wrote it."),
        ("uses_genie_one", "Answers from Genie."),
        ("not_a_question", "Genie"),
    ],
)
def test_other_things_with_the_same_word_are_no_hint(fact: str, text: str) -> None:
    assert words.hint_in(fact, text) is None


@pytest.mark.parametrize(
    ("sentence", "is_half"),
    [
        ("We never use Genie", True),
        ("It doesn’t store files", True),
        ("we dont store files", True),
        ("Nobody signs in", True),
        ("No, except for admins", True),
        ("We might add Genie", True),
        ("Today people sign in, only for setup", False),
        ("I am not sure", True),
        ("We plan to use Lakebase", True),
        ("It loads data every hour", False),
        ("A no-code tool that loads data", False),
        ("Not only analysts sign in", False),
        ("Notebooks run nightly", False),
    ],
)
def test_a_sentence_that_says_no_or_only_maybe(sentence: str, is_half: bool) -> None:
    assert words.half_no(sentence) is is_half


@pytest.mark.parametrize(
    ("sentence", "is_open"),
    [
        ("No, except for admins", True),
        ("Only for admins", True),
        ("Not yet", True),
        ("No, not for now", True),
        ("No, never", False),
    ],
)
def test_a_no_that_is_not_a_full_no(sentence: str, is_open: bool) -> None:
    assert words.only_maybe(sentence) is is_open


def test_no_person_signed_in_is_a_yes_to_running_alone() -> None:
    sentence = "It connects with no person signed in"
    assert words.half_no(sentence)
    assert not words.half_no(sentence, "runs_unattended")


@pytest.mark.parametrize(
    ("fact", "sentence", "is_no"),
    [
        ("uses_genie", "We never use Genie", True),
        ("uses_genie", "Genie is not used", True),
        ("uses_genie", "Genie? No", True),
        ("uses_genie", "SQL, yes; Genie, no", True),
        ("uses_jdbc", "We have no Genie, Lakebase or JDBC", True),
        ("uses_genie", "We use SQL, not Genie", True),
        ("uses_sql", "We use SQL, not Genie", False),
        ("uses_sql", "We use SQL and not Genie", False),
        ("uses_sql", "We never use Genie, we use SQL", False),
        ("uses_sql", "We never use Genie but run SQL", False),
        ("uses_sql", "It cannot work without SQL", False),
        ("uses_genie", "We use Genie", False),
        ("uses_genie", "We run hourly", False),
    ],
)
def test_a_no_is_about_the_thing_next_to_it(fact: str, sentence: str, is_no: bool) -> None:
    assert words.denies(fact, sentence) is is_no
