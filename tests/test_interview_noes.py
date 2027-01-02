"""Which words of a partner are a no (#568). A wrong one stands on the list that the partner
confirms, with their own words beside it. So a few may be wrong and a few may stay open: the rates
are held here, and the common forms one by one."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from codaf.validation.interview import Asked, Draft, Given, Heard, Talk, take
from codaf.validation.interview_words import LIST_WORDS

GENIE, SQL, JDBC, USERS = "uses_genie", "uses_sql", "uses_jdbc", "has_users"
# 200 that are no plain no, and 200 that are, by a writer who did not know the rule. It was
# corrected after them. For the real rate write new ones, and measure before you change anything
UNSEEN = json.loads(
    (Path(__file__).parent / "fixtures" / "interview_noes.json").read_text())


def _is_no(fact: str, text: str, quote: str, asked: bool) -> bool:
    """A no at once. One that waits for the second reader is none yet."""
    talk = Talk(
        Draft(partner_name="Acme", product_name="Acme Sync"),
        (Heard("t0", "Hello."), Heard("t1", text)), (Asked("t0", (fact,)),) if asked else ())
    draft, refused = take(talk, [Given(fact, "no", quote)], points=(), turn_id="t1", at="now")
    assert (fact in draft.answers) is not bool(refused)
    assert fact in {*draft.answers, *draft.hints}  # else it is open, and asked about
    return fact in draft.answers and draft.answers[fact].value == "no"


def test_most_plain_noes_are_kept_and_few_others() -> None:
    wrong = [r["text"] for r in UNSEEN["traps"] if _is_no(**_row(r))]
    left_open = [r["text"] for r in UNSEEN["plain"] if not _is_no(**_row(r))]
    assert len(wrong) <= 0.03 * len(UNSEEN["traps"]), wrong
    assert len(left_open) <= 0.25 * len(UNSEEN["plain"]), left_open


def _row(row: dict[str, Any]) -> dict[str, Any]:
    return {name: row[name] for name in ("fact", "text", "quote", "asked")}


@pytest.mark.parametrize("message", [
    "No, admins only.", "No, just for admins.", "Only for admins. No.", "No, except for admins.",
    "No, but admins can.", "Not yet.", "No, not at the moment.", "Not really.", "No, well, a bit.",
    "No, I mean yes.", "No. Wait, yes we do.", "No, we do.", "No, that comes with premium.",
    "Not in the free plan.", "Never without a warehouse.", "None of the free users.",
    "No... or do you mean the chat tab?", "No problem, we do.", "I'd say no?", "We do.", "Always.",
    "No, never on weekends.", "No, admins.", "No clue.", "No comment.", "Never mind.",
    "No promises.", "No way we skip that.", "No - admins", "No, pro", "No JDBC.",
    "No, Genie is in the app.", "No, SQL users ask it questions.",
])
def test_half_a_no_to_its_question_stays_open(message: str) -> None:
    for quote in {message, message.split(",")[0].split(".")[0]}:
        assert not _is_no(GENIE, message, quote, asked=True)


@pytest.mark.parametrize(("fact", "message"), [
    *((GENIE, f"We don't use Genie{rest}") for rest in (
        " by default.", " in Europe.", " for dashboards.", " yet.", "\nyet.", " directly.",
        " without a user.", " until it is enabled.", "?", ", but admins do.", " (only in beta).",
        ". Except in dashboards.", ". Admins can turn it on.", ". That changes in March.",
        ". It loads data every hour. Some customers do.",
        ". We don't use Genie for dashboards.", ". Not in the API anyway.",
        ". We show Genie answers in the app.", ". People ask questions in plain English.",
        ", strictly speaking.", ", officially.", ", save for one tab.",
        "\n\nAdmins do", " -admins do", ".Admins do")),
    (GENIE, "Technically we don't use Genie."),
    (GENIE, "By default, we don't use Genie."),
    (GENIE, "We show Genie answers in one tab. We don't use Genie."),
    (GENIE, "We never use Genie One."),
    (GENIE, "Not dashboards, Genie."),
    (GENIE, "I don't think we use Genie."),
    (GENIE, "Genie Desk is our product. We don't use Genie."),
    (SQL, "We use SQL, not Genie."),
    (SQL, "SQL not Genie."),
    (SQL, "We use SQL instead of Genie."),
    (SQL, "SQL yes, Genie no."),
    (SQL, "We don't use SQL Server."),
    (SQL, "We don't use SQL. We use JDBC."),  # who uses JDBC uses SQL
    (JDBC, "We don't use JDBC. The desktop client has a driver."),
])
def test_an_exception_a_doubt_or_another_thing_stays_open(fact: str, message: str) -> None:
    assert not _is_no(fact, message, message, asked=False)


@pytest.mark.parametrize("message", [
    "No.", "Nope", "nah", "Not at all", "No, never.", "No, we don't.", "No we don't",
    "No, it doesn't.", "No, thanks.", "No, nothing like that.", "No, we don't do that.",
    "As I said, no.", "That's not something we do.",
    "Right, we don't use Genie.", "No. We use SQL.", "No, it's read-only.",
])
def test_a_plain_no_to_its_question_is_kept(message: str) -> None:
    assert _is_no(GENIE, message, message, asked=True)
    assert "Genie" in message or not _is_no(GENIE, message, message, asked=False)


@pytest.mark.parametrize(("fact", "message"), [
    *((GENIE, m) for m in (
        "No Genie.", "We dont use genie", "Acme Sync never uses Genie.", "Genie is not used.",
        "Genie: no", "- Genie - no", "SQL yes, Genie no.", "SQL? Yes. Genie? No.",
        "SQL and APIs, no Genie.", "We don't use Lakebase, Genie or JDBC.",
        "Neither Genie nor Genie One.", "We don't use Genie. We never use Genie One.",
        "When a user opens it we load a table. We don't use Genie. It loads data every hour.")),
    (JDBC, "We use neither Genie nor JDBC."),
    (SQL, "We don't use SQL. We never use JDBC."),
    (USERS, "Nobody signs in to Databricks."),
])
def test_a_plain_no_that_names_it_is_kept(fact: str, message: str) -> None:
    assert _is_no(fact, message, message, asked=False)


@pytest.mark.parametrize("fact", list(LIST_WORDS))
def test_a_no_in_the_words_of_the_list_is_kept(fact: str) -> None:
    words = re.split(r", (?:SDKs|with|or) | \(", LIST_WORDS[fact])[0]
    assert _is_no(fact, f"We don't {words[0].lower()}{words[1:]}.", "We don't", asked=False)


# --- A no carries over a list ---------------------------------------------------------------------

# A long honest first message of the live test, made up. Each no in it holds alone, and it held
# none inside the message: the lists of other noes read as things that the product does
FIRST = (
    "Saltmarsh Flows lets data engineers build pipelines that transform data in Databricks. It"
    " calls Databricks APIs, SDKs and the CLI. It does not run SQL on Databricks, connect with"
    " JDBC, use Lakebase, or read and write tables through the Iceberg REST Catalog. It does not"
    " put files in a staging area, and it has no list where people pick a connector or data"
    " source. It does not move data from Databricks to other systems, and it does not run inside"
    " another partner's platform or host another partner's product. It does not show Genie"
    " answers, use Genie One, act as an AI agent, or chat with its users, and it is not a"
    " guardrail that Databricks calls to allow or deny a request. It has no dashboards or"
    " reports, does not read Unity Catalog metric views, and offers no data catalog or lineage."
    " It also does not monitor costs, jobs or data quality, manage who may see which data, or"
    " encrypt or tokenize data."
)
STAGES = "It does not put files in a staging area, and it has no list where people pick a connector or data source"  # noqa: E501
MOVES = "It does not move data from Databricks to other systems, and it does not run inside another partner's platform or host another partner's product"  # noqa: E501
SHOWS = "It has no dashboards or reports, does not read Unity Catalog metric views, and offers no data catalog or lineage"  # noqa: E501
RUNS = "It does not run SQL on Databricks, connect with JDBC, use Lakebase, or read and write tables through the Iceberg REST Catalog"  # noqa: E501
GENIES = "It does not show Genie answers, use Genie One, act as an AI agent, or chat with its users"


@pytest.mark.parametrize(("fact", "quote"), [
    ("stages_files", STAGES), ("has_connector_list", STAGES), ("is_reverse_etl", MOVES),
    ("is_embedded", MOVES), ("is_bi", SHOWS), ("uses_metric_views", SHOWS), ("is_catalog", SHOWS),
])
def test_a_no_holds_beside_other_noes_in_a_list(fact: str, quote: str) -> None:
    assert _is_no(fact, quote + ".", quote, asked=False)
    assert _is_no(fact, FIRST, quote, asked=False)


@pytest.mark.parametrize(("fact", "quote"), [
    (JDBC, RUNS), ("uses_lakebase", RUNS), ("uses_iceberg", RUNS), ("uses_genie_one", GENIES),
])
def test_the_no_carries_over_its_own_list(fact: str, quote: str) -> None:
    assert _is_no(fact, quote + ".", quote, asked=False)
    assert _is_no(fact, FIRST, quote, asked=False)


# A yes hidden after a list of noes: the part has its own subject and verb, so it is no list item
HIDDEN = [
    ("uses_lakebase", "It does not use JDBC or Iceberg, the app keeps its state in Lakebase.",
     "It does not use JDBC or Iceberg"),
    (GENIE, "We don't run Python or SQL, the help panel shows Genie answers.",
     "We don't run Python or SQL"),
    ("writes_data", "We don't stage files or run Python, the connector loads the rows into Delta"
     " tables.", "We don't stage files or run Python"),
    ("is_bi", "It doesn't use Genie One, Lakebase, Iceberg, the reports page shows dashboards.",
     "It doesn't use Genie One, Lakebase, Iceberg"),
    ("uses_iceberg", "No JDBC, no Lakebase, customers read our tables through the Iceberg REST"
     " catalog.", "No JDBC, no Lakebase"),
    ("is_orchestrator", "We don't schedule jobs, run Python, or touch the warehouse, our scheduler"
     " kicks off their Databricks jobs.", "We don't schedule jobs, run Python, or touch the"
     " warehouse"),
]


@pytest.mark.parametrize(("fact", "message", "quote"), HIDDEN)
@pytest.mark.parametrize(("late", "again"), [(False, False), (True, False), (True, True)])
def test_a_yes_after_a_list_of_noes_is_no_no(
    fact: str, message: str, quote: str, late: bool, again: bool
) -> None:
    """``again``: after the second look, with one more read to come. Before it nothing stands."""
    talk = Talk(Draft(track="connected_isv", description="A tool."),
                (Heard("t0", "A tool."), Heard("t1", message)))
    draft, _ = take(talk, [Given(fact, "no", quote)], points=(), turn_id="t1", at="now",
                    late=late, again=again)
    for answer in (draft.answers.get(fact), draft.pending.get(fact)):
        assert answer is None or answer.value != "no" or answer.waits


@pytest.mark.parametrize(("fact", "message", "quote"), [
    # Another sentence says something else: the partner could miss it beside the line
    (GENIE, "We don't use Genie. In the admin view it is switched on.", "We don't use Genie"),
    (GENIE, "We don't use Genie. Customers cannot turn it off.", "We don't use Genie"),
    (GENIE, "We don't use Genie. Lakebase is not used, but Genie is on for admins.",
     "We don't use Genie"),
    (GENIE, "We don't use Genie, customers ask in plain words and get answers.",
     "We don't use Genie"),
    (GENIE, "We don't use Genie or Lakebase, but admins do.", "We don't use Genie"),
    # A new clause ends the list, and so does a word that turns it around
    ("writes_data", "It does not run SQL, it writes the results to Delta tables.",
     "It does not run SQL, it writes the results to Delta tables"),
    (JDBC, "It does not run SQL, only connect with JDBC.",
     "It does not run SQL, only connect with JDBC"),
    (JDBC, "It does not run SQL, connect with JDBC in Europe, or use Lakebase.",
     "It does not run SQL, connect with JDBC in Europe, or use Lakebase"),
    ("uses_lakebase", "It does not run SQL, it uses Lakebase.",
     "It does not run SQL, it uses Lakebase"),
    (GENIE, "It does not run SQL, Genie answers questions in the app.",
     "It does not run SQL, Genie answers questions in the app"),
    (GENIE, "We don't use Genie. We do not use Lakebase although admins switched it on.",
     "We don't use Genie"),
])
def test_what_turns_a_list_around_is_no_no(fact: str, message: str, quote: str) -> None:
    assert not _is_no(fact, message, quote, asked=False)
