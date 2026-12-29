"""When a partner's words are a no about one thing (#568). Pure.

Each no stands on the list that the partner confirms, with their own words beside it. So this is a
cheap test and no grammar. A no is a part of a sentence with a word of denial and the name of the
thing. A sign of an exception, a condition or a doubt after it, or other words about the same thing
anywhere in the message, leave it open.

All of it works on sentences from ``interview_words.plain``.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from codaf.validation.interview_words import FOLLOWS_YES, NAMES, hints_at, no_or_unknown

_NO = re.compile(
    r"\b(?:no|nope|nah|not|never|none|neither|nobody|nothing|cannot"
    r"|(?:do|does|did|is|are|ca)nt)\b|n't\b")
# A comma in "Genie, Lakebase or JDBC" does not end a part
_PARTS = re.compile(
    r"(?!,(?: [^,']{1,30},){0,6} (?!we |it |you |there |neither )[^,']{1,30} (?:or|nor) )"
    r"[,;()]+(?: and\b)? ?"
    r"|(?::| -) (?!(?:no|nope|never)$)| and ")
_SIGN = re.compile(
    # An exception, a limit, a contrast
    # "Read-only", and "we only run queries", say what it does
    r"\b(?:except\w*|(?<!-)(?<!read )(?<!we )(?<!it )only|(?<!we )(?<!it )just"
    r"|unless|until|apart|aside|besides?|outside|beyond"
    r"|other than|but|al?though|though|however|while|whereas|some|certain|selected"
    r"|(?<!every )few|more(?! than)|most(?:ly)?|usually|often|normally|typically|generally"
    r"|occasionally|default|per se|well|bit|really|instead|different|same|else"
    r"|optional(?:ly)?|opt-in"
    # A condition, a time, an edition
    r"|if|when(?:ever)?|once(?! an? )|may|might|maybe|perhaps|could|would|will|soon|later|yet|now"
    r"|currently|today|moment|so far|anymore|old|planned|plans? to|roadmap|future|beta|pilot\w*"
    r"|preview|premium|enterprise|tier|edition|version|release|trial|paid|legacy|add-?ons?"
    r"|extras?|flags?|(?:enabl|disabl|activat|turn|switch|toggl)\w*"
    # A doubt, a correction, the words of others
    r"|actually|sorry|wait|correction|scratch|mis(?:take|spoke|read)|wrong|mean|meant|kidding"
    r"|think|believe|guess|know|sure|check|probably|idea|yes|yeah|yep|says?|told"
    r"|(?<!i )(?<!we )said)\b"
    # "Admins do", "customers asked for it"
    r"|\b(?:do|does|did|can|has|have|is|are)$|\.\."
    r"|(?<!^)\bit\b(?!'s)|\b(?:that|this|those|these)\b(?!'s)|(?<!genie )"
    r"\bone(?:$| (?:in|on|at|for)\b)"
    # "In Europe we do not", and "not in the API"
    r"|^(?:at least )?(?:not )?(?:for|in|on|at(?! all)|by|with|during)\b")
# In a denial: "we don't directly use Genie"
_HEDGE = re.compile(r"\b(?:who|much|directly|natively|alone|main|primary|ourselves|needs? to"
                    r"|without)\b")
# After the name: "Genie in Europe". The product itself is no limit, and neither is "in any way"
_LIMIT = re.compile(
    r"\b(?:in|on|for|from|with|during|at(?! all)|to|as|per|by|under|out|twice|every|before|after"
    r"|of)\b"
    r"(?! (?:any|databricks|us|it|this|that|what|(?:the )?data|our side"
    r"|(?:the|our|this) (?:product|app|tool|integration|platform|service))\b)")
# Genie is often described and not named
_ASKING = re.compile(
    r"\b(?:questions?|rooms?|spaces?|natural language|plain (?:words|english|language))\b")
_POLITE = ("thanks", "thank you", "right", "correct", "exactly")
_TAKES_BACK = re.compile(
    r"\b(?:sorry|correction|actually|wait|scratch|misspoke|misread|mistaken?|wrong|i meant?"
    r"|not sure|(?:do not|don't|dont) know)\b")


def _parts(sentence: str) -> list[str]:
    return [p.strip(" .!\"'-") for p in _PARTS.split(sentence) if p.strip(" .!?\"'-")]


def _names_any(part: str, facts: Collection[str] = tuple(NAMES)) -> bool:
    return any(NAMES[f].search(part) for f in facts if f in NAMES)


def _is_denial(part: str) -> bool:
    """One word of denial and no sign of a limit: "no" alone too. "We don't do that" and "it
    is not something we do" have none."""
    rest = re.sub(r"^(?:no|nope|nah) (?=(?:we|it|the|our|there|this)\b)", "", part)
    said = re.sub(r"\b(?:(?:what|something|anything) (?:we|it) \w+|that|this|those|it)$|^that is\b"
                  r"|\b(?:in|of|with|from) (?:it|this|that)\b", "", rest)
    return len(_NO.findall(rest)) == 1 and not (_SIGN.search(said) or _HEDGE.search(said))


def _denies(fact_id: str, part: str) -> bool:
    name = NAMES[fact_id].search(part)
    if not name or _LIMIT.search(part[name.end():]):
        return False
    # "Genie is not used". In "SQL not Genie" the no is about the other one
    after = _NO.search(part, name.end())
    return _is_denial(f"{part[:name.start()]}~{part[name.end():]}") and bool(
        _NO.search(part[:name.start()]) or (after and not _names_any(part[after.end():])))


def _is_bare(part: str) -> bool:
    """"No", "we don't do that": an answer only right after the question."""
    no = _NO.search(part)
    return _is_denial(part) and not _names_any(part) and not _LIMIT.search(part[no.end():])


def denies(fact_id: str, sentence: str) -> bool:
    """A part of it is plainly a no about exactly this thing."""
    return any(_denies(fact_id, p) for p in _parts(sentence))


def is_no(fact_id: str, message: Sequence[str], quoted: Collection[int], *, asked: bool) -> bool:
    """``message``: all its sentences. ``quoted``: which of them the quote touches. ``asked``: the
    question just before was about this thing, so "No" is enough."""
    parts = [_parts(s) for s in message]
    if any(s.rstrip().endswith("?") for s in message) or not any(
        _denies(fact_id, p) or (asked and _is_bare(p)) for i in quoted for p in parts[i]
    ):
        return False
    # Who uses JDBC uses SQL, so "we don't use SQL. We use JDBC" is no no to SQL
    same = [fact_id, *(f for f, other in FOLLOWS_YES.items() if other == fact_id)]

    # What limits a no comes after it. In the answer to its question it can also come first
    first = 0 if asked else min(
        i for i in quoted if any(_denies(fact_id, p) for p in parts[i]))

    def is_fine(part: str, after: bool) -> bool:
        if _denies(fact_id, part) or _is_bare(part):
            return True
        if NAMES[fact_id].search(part):
            return False
        if _is_denial(part):  # about something else, and not "not in the API"
            return not re.match(r"(?:not|never|none)\b", part)
        if any(hints_at(f, part) for f in same):
            return False
        if any(n.fullmatch(part.removesuffix(" yes")) for n in NAMES.values()):
            return True  # "SQL yes, Genie no"
        if asked and re.fullmatch(r"[\w-]+(?: [\w-]+)?", part) and part not in _POLITE:
            return False  # "No, admins"
        return not after or not (
            _SIGN.search(part) or (fact_id == "uses_genie" and _ASKING.search(part)))

    return all(is_fine(p, i >= first) for i, sentence in enumerate(parts) for p in sentence)


def takes_back(fact_id: str, message: Sequence[str], *, right_after: bool) -> bool:
    """A newer message opens a no: it names the thing in another way, or, ``right_after`` the no,
    corrects or doubts something. "I don't know" alone answers the next question."""
    parts = [p for s in message for p in _parts(s)]
    if any(NAMES[fact_id].search(p) and not _denies(fact_id, p) for p in parts):
        return True
    text = " ".join(message)
    return right_after and _TAKES_BACK.search(text) is not None and not (
        any(_is_denial(p) for p in parts) or (len(parts) == 1 and no_or_unknown(text)))


def only_others(fact_id: str, message: Sequence[str], others: Collection[str]) -> bool:
    """Asked about several things, all of the reply is about the others: "Only SQL"."""
    text = " ".join(message)
    return _names_any(text, others) and not hints_at(fact_id, text) and not any(
        _SIGN.search(re.sub(r"\b(?:only|just)\b", "", p)) or _NO.search(p)
        for s in message for p in _parts(s))
