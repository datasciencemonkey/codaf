"""Which words of a partner are plainly a no about exactly one thing (#568). Pure.

A wrong no takes a requirement away without a word. So nothing here lists what makes a no doubtful:
a sentence is a no only in one of a few fixed forms, with nothing left over. "We don't use Genie"
is one, "we don't use Genie by default" is not. A plain no in other words costs one question.

All of it works on sentences from ``interview_words.plain``.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from functools import lru_cache

from codaf.validation.interview_words import FOLLOWS_YES, hints_of, plain

_DATA = r"(?:any |your |customer )?data"
# The thing itself. Much narrower than the hints: no "SQL Server", "Jobs API" or "Genie One"
_NAMES: Mapping[str, re.Pattern[str]] = {
    fact: re.compile(rf"(?<![\w-])(?:{words})(?![\w-])") for fact, words in {
        "uses_sql": r"sql",
        "uses_api": r"apis?",
        "uses_jdbc": r"jdbc",
        "uses_lakebase": r"lakebase",
        "uses_iceberg": r"iceberg",
        "is_embedded": r"embedded|another partner's (?:platform|product)",
        "has_users": r"(?:sign(?:s|ed)?|log(?:s|ged)?)[ -]in(?: to databricks)?",
        "runs_unattended": r"unattended|on its own|by itself|without an? (?:person|user)",
        "touches_data": rf"(?:touch(?:es)?|access(?:es)?) {_DATA}(?: in databricks)?",
        "writes_data": rf"(?:loads?|ingests?|writes?|imports?) {_DATA}(?: (?:in)?to databricks)?",
        "stages_files": r"stages? (?:any )?files|staged files|staging area",
        "has_connector_list": r"list of connectors|connector (?:list|gallery|page)",
        "uses_genie": r"(?:answers from )?genie(?! one\b)",
        "uses_genie_one": r"genie one",
        "is_agent": r"ai agents?",
        "is_guardrail": r"guard-?rails?",
        "is_bi": r"dashboards?(?: (?:or|and) reports?)?|bi(?: tools?)?",
        "runs_python": r"(?:users' )?python(?: code)?",
        "uses_metric_views": r"metric views?",
        "is_transform": rf"transforms? {_DATA}(?: in databricks)?",
        "is_reverse_etl": r"reverse etl",
        "is_orchestrator": r"(?:starts? )?(?:any )?(?:databricks )?jobs",
        "is_catalog": r"data catalog",
        "is_observability": r"monitoring|observability",
        "is_data_security": r"manages? (?:data )?access",
        "is_data_privacy": r"(?:encrypts?|tokeni[sz]es?)(?: or (?:encrypts?|tokeni[sz]es?))?"
        rf" {_DATA}",
        "embeds_sharing": r"opensharing|delta sharing",
    }.items()
}

# In a form, "@" is the thing, "%" the name of another and "#" a hint of another
_NOT = r"(?:n't| not|nt)"
_WE = r"(?:(?:we|it|(?:the|our|this) (?:product|app|application|tool|integration|platform)) )"
_VERB = (
    r"(?:(?:uses?|have|has|needs?|supports?|offers?|includes?|shows?|calls?|runs?"
    r"|connects?(?: (?:with|to|through|over|via))?|integrates? with|works? with) )"
)
_ONE = r"(?:(?:any|an?|the|our) )*[@%#]"
# "Not dashboards, Genie" and "no dashboards and Genie" can be a yes to the last one
_THINGS = rf"{_ONE}(?:(?:, (?:no )?{_ONE})*(?:,? (?:or|nor)(?: no)?|,? and no) {_ONE})?"
_PRODUCT = r"(?:it|(?:the|our) (?:product|app))"
_USING = r"(?:using |running |calling )?"
_END = rf"(?: (?:in {_PRODUCT}|at all|anywhere|ever|either|integration|support|features?))*"
_DENIAL = re.compile(
    rf"(?:{_WE}?(?:(?:do|does|did){_NOT}|never)(?: ever)? {_VERB}?{_THINGS}"
    rf"|{_WE}?(?:{_VERB}|there (?:is|are) |there's )?no {_THINGS}"
    rf"|{_WE}?{_VERB}neither {_THINGS}"
    rf"|(?:(?:we|it) (?:are|is)|we're|it's|{_WE}is) not {_USING}{_THINGS}"
    rf"|{_WE}?(?:is|are)(?:n't|nt) {_USING}{_THINGS}"
    rf"|{_THINGS} (?:is|are){_NOT} (?:used|supported|needed|included|part of {_PRODUCT})"
    r"|[@%#](?:\?|:|,)? (?:no|nope|never|not at all)"
    rf"|not {_USING}{_THINGS}){_END}"
)
# Only for people who sign in: "guests don't sign in" is no no
_NOBODY = re.compile(r"(?:nobody|no one|no (?:person|user|users|people)|people (?:do|does)"
                     rf"{_NOT}|people never) (?:ever )?@{_END}")
_NO = (
    r"(?:no|nope|nah|never|none|neither|not (?:at all|for us)|nothing like that"
    r"|(?:that's|that is) not something we do)"
)
_BARE = re.compile(
    rf"(?:sorry,? )?{_NO}(?:,? (?:{_NO}|sorry|thanks))*(?:,? (?:we|it) (?:do|does|is|are){_NOT})?"
    rf"|(?:we|it) (?:do|does|is|are){_NOT}(?: plan to)?"
)
# What they do in place of it: "but we use SQL", "only dashboards"
_INSTEAD = re.compile(
    rf"(?:but )?{_WE}?(?:(?:only|just) )?{_VERB}?(?:(?:an?|the|our) )?%(?:(?:, | and | or )%)*"
    r"(?: only)?"
)
_WITH_VERB = re.compile(rf"(?:but )?{_WE}?(?:(?:only|just) )?{_VERB}")
_CLAUSE = re.compile(
    r"(?:\s*[,;]\s*(?:and |so )?| and | (?=but\b))"
    rf"(?={_WE}|(?:there|but|no|not|never|only|just|uses?|runs?)\b)"
)
_LEADING_NO = re.compile(r"(?:no|nope|nah) (?=we |it |our |the )")

# After a no these can be the thing itself: "admins can turn it on"
_BACK = re.compile(r"\b(?:it|its|it's|that|this|them|those|these)\b")


def names_it(fact_id: str, sentence: str) -> bool:
    """Something in it can be about this. Genie One is not Genie."""
    if fact_id == "uses_genie":
        return _NAMES[fact_id].search(sentence) is not None
    return next(hints_of(fact_id, sentence), None) is not None


@lru_cache(maxsize=4096)
def _reads_as(fact_id: str, sentence: str) -> str | None:
    """"denial": it says no to this thing, and all the rest is plain too. "bare": only "no".
    "other": about other things only. "fragment": the same without a verb, "but dashboards". None:
    anything else."""
    text = re.sub(r"[@%#]", "~", sentence).replace('"', "").removeprefix("- ").strip()
    text = re.sub(r"(?<!\.)(?:\.|!+)$", "", text)
    text = _NAMES[fact_id].sub("@", text)
    if _BARE.fullmatch(text):
        return "bare"
    if fact_id == "has_users" and _NOBODY.fullmatch(text):
        return "denial"
    for other, pattern in _NAMES.items():
        if other != fact_id:
            text = pattern.sub("%", text)
    for other in _NAMES:
        if other != fact_id:
            for hint in {m.group() for m in hints_of(other, text)}:
                text = re.sub(rf"(?<!\w){re.escape(hint)}(?!\w)", "#", text)
    found = set()
    for clause in _CLAUSE.split(_LEADING_NO.sub("", text)):
        if _BARE.fullmatch(clause):
            found.add("bare")
        elif _DENIAL.fullmatch(clause):
            found.add("denial" if "@" in clause else "other")
        elif _INSTEAD.fullmatch(clause):
            found.add("other" if _WITH_VERB.match(clause) else "fragment")
        else:
            return None
    return next(kind for kind in ("denial", "bare", "other", "fragment") if kind in found)


def denies(fact_id: str, sentence: str) -> bool:
    """It is plainly a no about exactly this thing."""
    return _reads_as(fact_id, sentence) == "denial"


def only_others(fact_id: str, message: Sequence[str]) -> bool:
    """All of it is plain and about other things: "Only SQL"."""
    return all(_reads_as(fact_id, s) in ("other", "fragment") for s in message)


def with_we(sentence: str, names: Collection[str | None]) -> str:
    """"Acme Sync never" as "we never". A product that is called after one of the things keeps
    its name."""
    for name in sorted({plain(n or "") for n in names}, key=len, reverse=True):
        if name and not any(p.search(name) for p in _NAMES.values()):
            sentence = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "we", sentence)
    return sentence


def is_plain_no(
    fact_id: str, message: Sequence[str], quoted: Collection[int], *, asked: bool
) -> bool:
    """``message``: all its sentences. ``quoted``: which of them the quote touches. ``asked``: the
    question just before was about this thing."""
    # Who uses JDBC uses SQL, so "we don't use SQL. We use JDBC" is no no to SQL
    same = [fact_id, *(f for f, other in FOLLOWS_YES.items() if other == fact_id)]
    if any(names_it(f, s) and not denies(f, s) for f in same for s in message):
        return False
    denials = [i for i in quoted if denies(fact_id, message[i])]
    if not denials and not (
        # A bare no: then what stands before it has to be plain too
        asked and any(_reads_as(fact_id, message[i]) == "bare" for i in quoted)
        and all(_reads_as(fact_id, s) for s in message)
    ):
        return False
    # Whatever follows can be an exception, however far away, unless it is plain itself
    after = message[min(denials or quoted) + 1:]
    return all(
        _reads_as(fact_id, s) not in (None, "fragment") and not _BACK.search(s) for s in after)
