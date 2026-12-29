"""Which sentences are kept as a no (#568). A wrong no takes a requirement away without a word, so
only a plain no about exactly this thing is kept. All others are asked, or stay open."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

import pytest

import interview_descriptions as described
from codaf.validation.interview import Asked, Draft, Given, Heard, Talk, take

GENIE, SQL = "uses_genie", "uses_sql"
API, JDBC, USERS, ALONE = "uses_api", "uses_jdbc", "has_users", "runs_unattended"

# (the fact, whether it was just asked about, the message). The quote is the message, and for a
# message that starts with "No" also that word alone
WRONG = [
    # A reply to its own question without any no
    *((GENIE, True, m) for m in (
        "We do.", "Absolutely.", "Correct.", "Always.", "It does, for every user.")),
    # An exception, or taken back
    *((GENIE, True, m) for m in (
        "No, admins only.", "No, just for admins.", "No, well, a bit.", "No, I mean yes.",
        "No. Wait, yes we do.", "No, we do.")),
    *((GENIE, False, m) for m in (
        "We don't use Genie by default.", "We don't use Genie besides in the admin view.",
        "We don't use Genie aside from one beta customer.",
        "We don't use Genie until the customer enables it.",
        "We don't use Genie. Admins can turn it on.")),
    # A no about something else
    (GENIE, False, "We never use Genie One."),
    (SQL, False, "We use SQL instead of Genie."),
    (SQL, False, "We use SQL rather than Genie."),
    (SQL, False, "We use SQL, not Genie."),
    (SQL, False, "We don't just use SQL, we also call the API."),
    (SQL, False, "We can't not use SQL."),
    (GENIE, False, "Nothing beats Genie for our users."),
    (GENIE, False, "We never stop using Genie."),
    # Written before the rule was tried on them
    (GENIE, True, "Not in the free plan."),
    (GENIE, True, "No, that comes with the premium tier."),
    (GENIE, True, "Sure thing."),
    (GENIE, True, "No. Only our analysts see it."),
    (GENIE, True, "No... or do you mean the chat tab?"),
    (GENIE, True, "No, it shows up in dashboards."),
    (GENIE, True, "No, only nightly."),
    (GENIE, True, "No problem, we have that."),
    (GENIE, True, "Never without a warehouse."),
    (GENIE, False, "We don't use Genie in Europe."),
    (GENIE, False, "Guests don't use Genie."),
    (GENIE, False, "By default, we don't use Genie."),
    (GENIE, False, "For SQL users, we don't use Genie."),
    (GENIE, False, "We don't use Genie. SQL users do."),
    (GENIE, False, "We don't use Genie. We run hourly. Some customers do."),
    (GENIE, False, "We don't use Genie?"),
    (GENIE, False, "We don't hide Genie."),
    (GENIE, False, "We don't use SQL and use Genie."),
    (GENIE, False, "Version 1 has no Genie."),
    (GENIE, False, "We don't only use Genie."),
    (API, False, "We don't use the Jobs API."),
    (SQL, False, "We don't use SQL Server."),
    (USERS, False, "Guests never sign in."),
    ("writes_data", False, "We never load files."),
]

PLAIN = [
    *((GENIE, True, m) for m in (
        "No.", "Nope", "Not at all", "No, we don't use Genie.", "No, but we use SQL.",
        "Nope, only dashboards")),
    *((GENIE, False, m) for m in (
        "No, we don't use Genie.", "We don't use Genie at all.", "We have no Genie integration.",
        "We never use Genie.", "SQL and APIs, no Genie.", "SQL? Yes. Genie? No.",
        "We use SQL, not Genie.")),
    # Written before the rule was tried on them
    (GENIE, True, "no"),
    (GENIE, True, "No, never."),
    (GENIE, True, "No, we don't."),
    (GENIE, True, "No, it doesn't."),
    (GENIE, True, "No, not at all."),
    (GENIE, True, "Sorry, no."),
    (GENIE, True, "No. We use SQL."),
    (GENIE, False, "Our product does not use Genie."),
    (GENIE, False, "Acme Sync never uses Genie."),
    (GENIE, False, "We dont use genie"),
    (GENIE, False, "Genie is not used."),
    (GENIE, False, "There is no Genie."),
    (GENIE, False, "We don't use Lakebase, Genie or JDBC."),
    (JDBC, False, "We use neither Genie nor JDBC."),
    (USERS, False, "Nobody signs in to Databricks."),
    (USERS, False, "People don't sign in."),
    (ALONE, False, "It never runs unattended."),
    ("is_guardrail", False, "It is not a guardrail."),
    ("writes_data", False, "We never load data into Databricks."),
    ("stages_files", False, "We don't stage files."),
    ("is_orchestrator", False, "We don't run any jobs."),
]

# A second round, written after the rule stood
WRONG += [
    (GENIE, True, "No, not really."),
    (GENIE, True, "Nope, not anymore, well, in the beta."),
    (GENIE, True, "No, only SQL people get it."),
    (GENIE, True, "None of the free users."),
    (GENIE, True, "No, never on weekends."),
    (GENIE, True, "No, just dashboards and that chat thing."),
    (GENIE, True, "Not that I know of."),
    (GENIE, True, "I'd say no."),
    (GENIE, True, "No, we don't, except in the lab."),
    (GENIE, True, "Did you mean SQL? No."),
    (GENIE, False, "We don't use Genie much."),
    (GENIE, False, "We never use Genie with SQL."),
    (GENIE, False, "We don't use Genie, dashboards do."),
    (GENIE, False, "We don't use Genie and dashboards together."),
    (GENIE, False, "We don't use Genie. That changes in March."),
    (GENIE, False, "We don't use Genie. Yes, with SQL we do."),
    (GENIE, False, "The old app had no Genie."),
    (GENIE, False, "No Genie, no fun."),
    (GENIE, False, "They told us: no Genie."),
    (SQL, False, "It's not only SQL."),
    (SQL, False, "No SQL needed from the user."),
    (SQL, False, "It is not SQL that is slow."),
    ("is_bi", False, "We have no static dashboards."),
    (USERS, False, "People don't sign in twice."),
    ("is_orchestrator", False, "We have no failed jobs."),
    ("touches_data", False, "We never store data."),
    ("runs_python", False, "It never runs untrusted Python."),
    ("is_data_privacy", False, "We don't encrypt data ourselves."),
]
# Found by trying to get around the rule
WRONG += [
    (GENIE, False, "Not dashboards, Genie."),
    (GENIE, False, "We don't use dashboards, Genie."),
    (GENIE, False, "No dashboards and Genie."),
    (GENIE, False, "We don't use dashboards, only Genie."),
    (GENIE, False, "We don't use Genie\n\nAdmins do"),
    (GENIE, False, "We don't use Genie. Admins with SQL access turn it on."),
    (GENIE, False, "Genie is there for the admins of each team. We don't use Genie."),
]
PLAIN += [
    (GENIE, True, "Nah"),
    (GENIE, True, "No!"),
    (GENIE, True, "No, never. We use SQL."),
    (GENIE, True, "No we don't"),
    (GENIE, True, "We don't."),
    (GENIE, True, "No, neither."),
    (GENIE, True, "No, thanks."),
    (GENIE, True, "No, none."),
    (GENIE, True, "No Genie."),
    (GENIE, True, "No, there is no Genie."),
    (GENIE, False, "We do not use Genie or Genie One."),
    (GENIE, False, "Genie: no"),
    (GENIE, False, "We don't use Genie. We never use Genie One."),
    (GENIE, False, "It doesn't show answers from Genie."),
    (GENIE, False, "We don't have Genie, and we don't have dashboards."),
    (GENIE, False, "Our app has no Genie features."),
    (GENIE, False, "Genie isn't used."),
    ("is_bi", False, "It has no dashboards or reports."),
    ("is_bi", False, "It isn't a BI tool."),
    ("uses_lakebase", False, "We don't use Lakebase, and we don't plan to."),
    ("is_agent", False, "It's not an AI agent."),
    ("is_data_privacy", False, "It doesn't encrypt or tokenize data."),
    ("runs_python", False, "We never run Python."),
    (API, False, "We don't call any APIs."),
]

# An exception somewhere after the no: found in review
WRONG += [(GENIE, False, f"We don't use Genie.{after}") for after in (
    " Except in dashboards.", " Just for the BI view.", " Well, apart from the SQL assistant.",
    " Only in the SQL editor.", " Only when the customer brings SQL warehouses.",
    " Unless the customer has dashboards.", " Apart from reports.", " Not in the API anyway.",
    " Outside of the chat assistant.", "\n- except for the pilot with dashboards",
    " We use SQL. Although honestly some of our enterprise customers do turn that on in the admin"
    " console.",
    " Sorry, I was thinking of Lakebase. We show its answers in every dashboard.",
)]
WRONG += [
    # A no to the thing, and a yes to what cannot be without it
    (SQL, False, "We don't use SQL. We use JDBC."),
    (SQL, True, "No. We use JDBC."),
    (SQL, True, "No, only JDBC."),
    (GENIE, True, "Not really."),
    (GENIE, True, "No, not at the moment."),
    (GENIE, False, "We're not using Genie at the moment."),
    # Plain, and refused all the same: "it" can be the thing. That costs a question
    (GENIE, False, "We don't use Genie. It loads CRM data into Delta every hour."),
]
# Found by trying to get around the rule again
WRONG += [
    (GENIE, False, "We don't use Genie. But dashboards."),
    (GENIE, False, "We don't use Genie. Dashboards only."),
    (GENIE, True, "No. The dashboards."),
    (GENIE, True, "Only for admins. No."),
    # Before the no
    (GENIE, True, "Customers can enable it. We don't use Genie."),
    (GENIE, True, "We sync stock levels. We don't use Genie."),
    (GENIE, False, "Admins see it. We don't use Genie."),
    (GENIE, True, "Yes, we do."),
    (GENIE, True, "Yes, no."),
    (SQL, False, "SQL yes, Genie no."),
]
# 40 more, written before the rule was changed
WRONG += [(GENIE, False, f"We don't use Genie. {after}") for after in (
    "The dashboards page is another story.",
    "Dashboards have a tab with its answers.",
    "Our API can call it.",
    "One customer has it next to the reports.",
    "We use SQL. The chat assistant is different, though.",
    "We use SQL. We use jobs. And in the BI module you can ask questions in plain words.",
    "Python notebooks can.",
    "Lakebase customers get the add-on.",
    "The SQL team built a tab with this.",
    "Reports are an exception.",
    "We have a flag for this in the jobs settings.",
    "For metric views we make an exception.",
    "People who sign in with OAuth see more.",
    "With the premium API you get answers too.",
    "We use dashboards. Those have a question box.",
    "At least not in the SQL part.",
    "I mean in the API. The dashboards are richer.",
    "Though in the catalog view we embed a room.",
    "We use JDBC. The rest depends on the workspace and on the SQL warehouse.",
    "That was the old version with dashboards.",
    "The connector does when permissions allow.",
    "Our agents talk to a space sometimes.",
    "We only link to a room from the dashboard.",
    "Not from SQL. From the dashboard, yes.",
)]
WRONG += [(GENIE, True, f"No. {after}") for after in (
    "Dashboards only link to a space.",
    "It has dashboards.",
    "We use SQL. Admins have a chat with their data.",
    "Except where reports need answers.",
    "We use dashboards and they include this.",
    "Unless you count the SQL assistant.",
    "In the API, yes.",
    "We use SQL. Then again, there is the space for finance reports.",
)]
WRONG += [(fact, False, message) for fact, message in (
    (SQL, "We don't use SQL. The reports send a few queries."),
    (JDBC, "We don't use JDBC. Older SQL clients still can."),
    (USERS, "Nobody signs in. Only for dashboards."),
    (USERS, "People don't sign in. The API setup needs an admin login once."),
    ("uses_lakebase", "We never use Lakebase. The jobs keep their state in that."),
    ("is_bi", "We have no dashboards. SQL results come with a small chart."),
    ("is_orchestrator", "We don't run any jobs. The API starts one at night."),
    ("runs_python", "We never run Python. Except in notebooks."),
)]
PLAIN += [
    (GENIE, False, "We're not using Genie."),
    (GENIE, False, "We aren't using Genie."),
    (GENIE, False, "We are not using Genie."),
    (GENIE, False, "SQL, not using Genie."),
    (GENIE, False, "Genie isn't part of the product."),
    (GENIE, False, "There's no Genie in the product."),
    ("is_orchestrator", False, "It doesn't start jobs."),
    (GENIE, True, "No, not for us."),
    (GENIE, True, "No, nothing like that."),
    (GENIE, True, "No, that's not something we do."),
    (GENIE, False, "We don't use Genie. We use SQL. We never use Lakebase."),
    (GENIE, False, "We don't use Genie. Acme Sync uses SQL."),
    (SQL, False, "We don't use SQL. We never use JDBC."),
    (JDBC, True, "No. We use SQL."),
    *((GENIE, True, m) for m in (
        "Right, we don't use Genie.", "Correct, we don't use Genie.", "Yes, we don't use Genie.",
        "As I said, we don't use Genie.", "Still no.", "No, as I said.", "No, we don't do that.",
        "No, we don't have that.")),
    *((GENIE, False, m) for m in (
        "Neither Genie nor Genie One.", "Genie - no", "- Genie: no", "Nothing with Genie.",
        "SQL yes, Genie no.")),
    ("uses_genie_one", False, "Neither Genie nor Genie One."),
]


def _refusals(fact: str, asked: bool, message: str) -> list[str | None]:
    talk = Talk(
        Draft(partner_name="Acme", product_name="Acme Sync"),
        (Heard("t0", "Hello."), Heard("t1", message)),
        (Asked("t0", (fact,)),) if asked else ())
    codes = []
    for quote in {message, "No"} if asked and re.match(r"No\b", message) else {message}:
        _, refused = take(
            talk, [Given(fact, "no", quote)], points=(), turn_id="t1", at="now")
        codes.append(refused[0].code if refused else None)
    return codes


@pytest.mark.parametrize(("fact", "asked", "message"), WRONG)
def test_what_is_not_plainly_a_no_is_refused(fact: str, asked: bool, message: str) -> None:
    assert None not in _refusals(fact, asked, message)


@pytest.mark.parametrize(("fact", "asked", "message"), PLAIN)
def test_a_plain_no_is_kept(fact: str, asked: bool, message: str) -> None:
    """The partner is not asked again about what they clearly said."""
    assert set(_refusals(fact, asked, message)) == {None}


def test_a_product_that_is_called_after_the_thing_keeps_its_name() -> None:
    """"Genie Desk" read as "it" would hide that the message speaks of Genie."""
    said = "Genie Desk is our product for the finance teams. We don't use Genie."
    talk = Talk(Draft(product_name="Genie Desk"), (Heard("t0", said),))
    _, refused = take(
        talk, [Given(GENIE, "no", "We don't use Genie")], points=(), turn_id="t0", at="now")
    assert refused


def _what_counts(text: str, fact: str, quote: str, *, asked: bool = False) -> str:
    talk = Talk(
        Draft(partner_name="Acme", product_name="Acme Sync"),
        (Heard("t0", "Hello."), Heard("t1", text)),
        (Asked("t0", (fact,)),) if asked else ())
    draft, refused = take(talk, [Given(fact, "no", quote)], points=(), turn_id="t1", at="now")
    if fact in draft.listed:
        assert fact not in {*draft.answers, *draft.hints} and refused[0].code == "listed"
        assert (draft.listed[fact].value, draft.listed[fact].quote) == ("no", quote)
        return "on the list"
    return "said" if fact in draft.answers else "open"


def _each(plain: tuple[described.Described, ...], more: tuple[tuple[str, str], ...]) -> list[Any]:
    return [
        *((text, fact, quote) for text, noes in plain for fact, quote in noes),
        *((text.replace("{}", described.THE_NO[fact]), fact, described.THE_NO[fact])
          for fact, text in more)]


def test_a_plain_no_in_an_ordinary_description_costs_no_question() -> None:
    """Not every one: a sentence that nobody can tell leaves it open. This holds how many."""
    counts = Counter(
        _what_counts(*row) for row in _each(described.ORDINARY, described.MORE_ORDINARY))
    assert counts["open"] <= 10 and counts.total() == 51, counts


@pytest.mark.parametrize(
    ("text", "fact", "quote"),
    _each(described.WITH_EXCEPTION, described.MORE_WITH_EXCEPTION))
def test_an_exception_in_a_description_leaves_it_open(text: str, fact: str, quote: str) -> None:
    assert _what_counts(text, fact, quote) == "open"


@pytest.mark.parametrize(("fact", "asked", "message"), WRONG)
def test_no_wrong_no_gets_on_the_list_with_a_quote(fact: str, asked: bool, message: str) -> None:
    ordinary = {"It loads CRM data into Delta every hour.", "We sync stock levels."}
    expected = "on the list" if any(s in message for s in ordinary) else "open"
    assert _what_counts(message, fact, message.strip(), asked=asked) == expected
