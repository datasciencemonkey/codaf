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

from codaf.validation.interview_words import FOLLOWS_YES, LIST_WORDS, hints_of, plain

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
    r"|[@%#](?:\?|:|,| -)? (?:no|nope|never|not at all)"
    rf"|not {_USING}{_THINGS}|neither {_THINGS}|nothing with {_THINGS}){_END}"
)
# "SQL yes, Genie no"
_EACH = r"(?:\?|:|,| -)? (?:yes|no)"
_ONE_BY_ONE = re.compile(rf"[@%]{_EACH}(?:[,;] (?:and |but )?[@%]{_EACH})*")
# Only for people who sign in: "guests don't sign in" is no no
_NOBODY = re.compile(r"(?:nobody|no one|no (?:person|user|users|people)|people (?:do|does)"
                     rf"{_NOT}|people never) (?:ever )?@{_END}")
_NO = (
    r"(?:no|nope|nah|never|none|neither|not (?:at all|for us)|nothing like that"
    r"|(?:that's|that is) not something we do|still no|as (?:i|we) said)"
)
# After its question only: "yes, we don't use Genie"
_AGREES = re.compile(r"(?:right|correct|exactly|yes|yeah|as (?:i|we) said),? ")
_THAT = r"(?: (?:do|have|use|need) (?:that|this|it))?"
_BARE = re.compile(
    rf"(?:sorry,? )?{_NO}(?:,? (?:{_NO}|sorry|thanks))*"
    rf"(?:,? (?:we|it) (?:do|does|is|are){_NOT}{_THAT})?"
    rf"|(?:we|it) (?:do|does|is|are){_NOT}(?: plan to|{_THAT})?"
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
    if _ONE_BY_ONE.fullmatch(text):
        ours = re.search(rf"@{_EACH}", text)
        return "other" if ours is None else "denial" if ours.group().endswith("no") else None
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


def _is_named_otherwise(fact_id: str, message: Sequence[str]) -> bool:
    """The message also speaks of it without a no. Who uses JDBC uses SQL, so "we don't use SQL.
    We use JDBC" is no no to SQL."""
    same = [fact_id, *(f for f, other in FOLLOWS_YES.items() if other == fact_id)]
    return any(names_it(f, s) and not denies(f, s) for f in same for s in message)


def is_plain_no(
    fact_id: str, message: Sequence[str], quoted: Collection[int], *, asked: bool
) -> bool:
    """``message``: all its sentences. ``quoted``: which of them the quote touches. ``asked``: the
    question just before was about this thing."""
    if asked:
        message = [_without_yes(fact_id, s) for s in message]
    if _is_named_otherwise(fact_id, message):
        return False
    kinds = [_reads_as(fact_id, s) for s in message]
    denials = [i for i in quoted if kinds[i] == "denial"]
    if not denials and (
        # A bare no counts only when all of the reply is plain
        not asked or None in kinds or "bare" not in {kinds[i] for i in quoted}
    ):
        return False
    first = min(denials or quoted)
    # Whatever follows can be an exception, however far away, unless it is plain itself. In a
    # reply to its question that is so for what stands before it too
    if asked and None in kinds[:first]:
        return False
    if any(kinds[i] is None and _can_be_an_exception(fact_id, message[i]) for i in range(first)):
        return False
    return all(
        kind not in (None, "fragment") and not _BACK.search(s)
        for kind, s in zip(kinds[first + 1:], message[first + 1:], strict=True))


def _without_yes(fact_id: str, sentence: str) -> str:
    """"Right, we don't use Genie" is a no."""
    rest = _AGREES.sub("", sentence, count=1)
    return rest if _AGREES.match(sentence) and denies(fact_id, rest) else sentence


# --- A plain no among ordinary sentences: only for the list that the partner confirms ------------

_GROUP = (
    r"(?:admin(?:istrator)?|customer|client|user|guest|people|person|team|analyst|engineer"
    r"|developer|partner|manager|member|owner|tenant"
    r"|everyone|somebody|someone|anyone)s?"
)
_LIMIT = re.compile(
    r"\b(?:except\w*|only|just|unless|until|apart|aside|besides?|outside|but|al?though|however"
    r"|though|while|whereas|some\w*|occasionally|certain|selected|few|most(?:ly)?|usually|often"
    r"|normally|default|generally|actually|sorry|wait|correction|mistake|instead|rather|yes|yeah"
    r"|yep|sure|optional(?:ly)?|if|when(?:ever)?|where|may|might|could|can|would|will|should"
    r"|soon|later|yet|now|currently|today|planned|plans? to|roadmap|future|beta|pilot"
    r"|preview|premium|enterprise|tier|edition|version|release|trial|paid|add-?ons?|extras?"
    r"|flags?|toggles?|settings?|enabl\w+|disabl\w+|turn\w*|switch\w*|different|another|same|more|less|demand|request"
    r"|there|one(?! (?:table|row|file|record|schema|column|volume|hour|minute|day)\b)"
    r"|others?|similar|else|special|labs?|internal\w*|not|never|no|without"
    r"|(?:is|are|it's|goes) (?:on|off|live|there|available|possible))\b"
)
# What it does, in words that do not name it. Only where the hints do not have them
_GENIE = re.compile(
    r"\b(?:questions?|answers?|asks?|asked|chat\w*|spaces?|rooms?|assistants?|natural language"
    r"|plain (?:words|english|language))\b"
)
_LIKE = {
    "uses_genie": _GENIE,
    "uses_genie_one": _GENIE,
    "is_bi": re.compile(r"\b(?:pages?|screens?|overviews?)\b"),
    "uses_sql": re.compile(r"\b(?:select|statements?)\b"),
    "uses_lakebase": re.compile(r"\bdatabricks database\b|\bdatabase (?:on|in) databricks\b"),
}
# "Them" can be these
_MANY = frozenset({"uses_api", "is_bi", "stages_files", "is_orchestrator", "uses_metric_views",
                   "is_agent", "is_guardrail", "is_embedded", "has_connector_list"})
_IS_A = re.compile(r"we (?:is|are|build|offer) (?:an?|the|our)\b")
_SIGN_IN = re.compile(r"(?:people|users|customers) (?:sign|log) in(?: to databricks)?"
                      r"(?: with (?:oauth|sso|single sign-on))?")
# What an ordinary sentence about the product looks like: it moves data, or says how it connects
_MOVES = (
    r"(?:load|sync|read|write|cop[iy]e?|send|import|export|ingest|pull|push|move|store|create"
    r"|transform|clean|merge|stream|replicate|collect|capture|fetch(?:e)?|check|encrypt"
    r"|refresh(?:e)?|update|log|keep)s?"
)
_DATA_WORD = (
    r"(?:data(?:bricks|sets?)?|tables?|rows?|records?|files?|columns?|events?|changes|schemas?"
    r"|volumes?|delta|results?|counts?|quer(?:y|ies)|our own)"
)
_PART = r"(?:connection|connector|pipeline|app|product|tool|integration|platform|service)"
_THE = r"(?:(?:the|our|every|each) )"
_SUBJECT = rf"(?:(?:and |then |also )?(?:we|it|{_THE}{_PART}) )"
_ORDINARY = re.compile(
    rf"{_SUBJECT}{_MOVES} (?!(?:in|for|on|at|inside|under|with)\b)(?=.*\b{_DATA_WORD}\b).*"
    rf"|{_SUBJECT}(?:(?:connect|authenticate)s?|goe?s?) (?:with|through|over|to) .*"
    rf"|{_SUBJECT}calls? (?:the |our )?(?:[\w-]+ ){{0,3}}(?:apis?|warehouse)(?: directly)?"
    r"|(?:we|it) runs? (?:every|once an?) [\w-]+"
    r"|we (?:is|are) an? .*"
    rf"|{_THE}?(?:data|files?|tables?|records?|rows?|events?|changes|results?|loads?|exports?)"
    rf" (?:{_MOVES}|lands?|arrives?|comes?|goe?s?|takes?|(?:is|are) (?:stored|cached|managed"
    r"|encrypted|loaded|copied|written|refreshed|updated|created|merged|cleaned)) .*"
)
_USES = re.compile(rf"(?:{_SUBJECT}uses? |oauth is used)(.*)")
_AROUND = frozenset("the a an our own and or for with to of databricks connection".split())


def _can_be_an_exception(fact_id: str, sentence: str) -> bool:
    """A word in it can limit the no, or it is about some people, or "it" can be the thing."""
    text = sentence.strip(" .!?")
    if _SIGN_IN.fullmatch(text):
        return False
    rest = text.partition(" ")[2].replace("of its own", "")
    if fact_id not in _MANY:
        rest = re.sub(r"\bthem\b", "", rest)  # "reads the tables and sends them on"
    if _LIMIT.search(text) or _BACK.search(rest) or re.search(r"[():]|\.\.", sentence):
        return True
    if fact_id in _LIKE and _LIKE[fact_id].search(text):
        return True
    return not _IS_A.match(text) and re.search(rf"\b{_GROUP}\b", text) is not None


def is_ordinary(fact_id: str, sentence: str) -> bool:
    """It says what the product does, and cannot be an exception to a no before it."""
    if _reads_as(fact_id, sentence) in ("denial", "other") and not _BACK.search(sentence):
        return True
    text = sentence.strip(" .!?")
    if _can_be_an_exception(fact_id, sentence):
        return False
    if uses := _USES.fullmatch(text):
        rest = uses.group(1)
        for fact in LIST_WORDS:
            for hint in {m.group() for m in hints_of(fact, rest)}:
                rest = re.sub(rf"(?<!\w){re.escape(hint)}(?!\w)", " ", rest)
        return _AROUND.issuperset(rest.replace(",", " ").split())
    # "It loads data and the board gets a summary": the second part can be the exception
    parts = re.split(r", (?:and )?| and ", text)
    return bool(_SIGN_IN.fullmatch(text) or _ORDINARY.fullmatch(text)) and all(
        len(p.split()) < 3 or re.search(rf"\b{_DATA_WORD}\b", p) or re.match(rf"{_MOVES}\b", p)
        for p in parts[1:])


def is_no_for_the_list(fact_id: str, message: Sequence[str], quoted: Collection[int]) -> bool:
    """A full denial that names the thing, among ordinary sentences: "We don't use Genie. It loads
    CRM data every hour." Good enough for the list, where the partner confirms it."""
    denials = [i for i in quoted if denies(fact_id, message[i])]
    if not denials or _is_named_otherwise(fact_id, message):
        return False
    return all(
        is_ordinary(fact_id, s) if i > min(denials) else (
            _reads_as(fact_id, s) is not None or not _can_be_an_exception(fact_id, s))
        for i, s in enumerate(message) if i not in denials)
