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

from codaf.validation.interview_words import FOLLOWS_YES, NAMES, hints_at

_NO = re.compile(
    r"\b(?:no|nope|nah|not|never|none|neither|nobody|nothing|cannot"
    r"|(?:do|does|did|is|are|ca)nt)\b|n't\b")
# A comma in "Genie, Lakebase or JDBC" does not end a part
_PARTS = re.compile(
    r"(?!,(?: [^,']{1,30},){0,6} (?!we |it |you |there |neither )[^,']{1,30} (?:or|nor) )"
    r"[,;()]+(?: and\b)? ?"
    r"|(?::| -) (?!(?:no|nope|never)$)| and ")
# An exception, a time, a doubt or a correction
_DOUBT = (
    r"\b(?:except\w*|save for|unless|apart from|aside from|besides|other than|al?though|though"
    r"|not yet|maybe|perhaps|planned|roadmap|pilot\w*|beta|optional(?:ly)?"
    r"|actually|sorry|wait|hang on|hold on|oops|hmm+|well|correction|scratch|strike|forget|ignore"
    r"|disregard|(?:take|took) (?:that|it) back|too (?:soon|fast|quickly)|second thought"
    r"|come to think|misspoke|misread|mistaken?|wrong|i meant?|i forgot|kidding|not sure"
    r"|(?:do not|don't|dont) know|not (?:quite |really |entirely )?(?:right|true|correct"
    r"|certain))\b"
    # "Admins do"
    r"|\b(?:do|does|did)$"
)
# Words about today. A no with them is a no about today, and the second reader decides that: "We
# don't use Genie for now". So the strict test alone never takes them (``_SIGN``), and
# ``about_today`` looks at a no without them
_TODAY = (
    r"(?:for |as of |right )?now|for the time being|currently|today|(?:at the )?moment|so far|yet")
_SIGN = re.compile(
    _DOUBT
    # A limit, a contrast. "Read-only", and "we only run queries", say what it does
    + r"|\b(?:(?<!-)(?<!read )(?<!we )(?<!it )only|(?<!we )(?<!it )just"
    r"|until|apart|aside|besides?|outside|beyond|but|however|while|whereas|some|certain|selected"
    r"|(?<!every )few|more(?! than)|most(?:ly)?|usually|often|normally|typically|generally"
    r"|occasionally|default|per se|strictly|technically|officially|bit|really|instead|different"
    r"|same|else|opt-in"
    # A condition, a time, an edition
    r"|if|when(?:ever)?|once(?! an? )|may|might|could|would|will|soon|later|" + _TODAY
    + r"|anymore|old|plans? to|future"
    r"|preview|premium|enterprise|tier|edition|version|release|trial|paid|legacy|add-?ons?"
    r"|extras?|flags?|(?:enabl|disabl|activat|turn|switch|toggl)\w*"
    # A doubt, the words of others
    r"|mean|meant|think|believe|guess|know(?:ledge)?|sure|check|probably|idea|yes|yeah|yep|says?|told"
    r"|(?<!i )(?<!we )said)\b"
    # "Customers asked for it"
    r"|\b(?:can|has|have|is|are)$|\.\."
    r"|(?<!^)\bit\b(?!'s)|\b(?:that|this|those|these)\b(?!'s)|(?<!genie )"
    r"\bone(?:$| (?:in|on|at|for)\b)"
    # "In Europe we do not", and "not in the API"
    r"|^(?:at least )?(?:not )?(?:for|in|on|at(?! all)|by|with|during)\b")
# What turns a no around: an exception, a contrast, a doubt or a correction. It ends the list that
# a no carries over: "We don't use SQL or Lakebase, but admins do"
_TURNS = re.compile(
    _DOUBT + r"|\b(?:but|however|while|whereas|instead|only|just|unlike|rather)\b")
# A new clause, which ends that list too: "It does not run SQL, it writes Delta tables", "Genie is
# in the app"
_CLAUSE = re.compile(
    r"(?:(?:or|and|nor) )?(?:we|it|they|you|i|there)\b"
    r"|(?:[\w'-]+ ){1,3}(?:is|are|was|were|does|do|did|has|have|had|can|could|will|would)\b")
# A part with its own subject, which is no item of the list either: "the app keeps its state in
# Lakebase", "customers read our tables". An item begins with its verb: "connect with JDBC"
_SUBJECT = re.compile(
    r"(?:(?:or|and|nor) )?(?:(?:the|a|an|our|their|its|his|her|my|your|this|that|these|those|each"
    r"|every|some|all|any|most|many)\b|[\w-]*[^\Wsu]s'?(?:\s|$))")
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
# "No", "we don't do that", "nothing like that"
_BARE = frozenset(
    "no nope nah not never none neither nothing negative at all ever we i it they you there do does"
    " did is are have use need offer support so that this those it's that's there's something"
    " anything like of as said still any the our in product app thanks sorry us".split())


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
    """Nothing but a no: an answer only right after the question. "No clue" is none."""
    return _is_denial(part) and _BARE.issuperset(re.findall(r"[\w'-]+", _NO.sub(" ", part)))


def _carried(parts: Sequence[str]) -> list[bool]:
    """Which parts a no carries over, besides those with a word of denial: "It does not run SQL,
    connect with JDBC, or use Lakebase". Until a new clause, or a word that turns it around."""
    out, on = [], False
    for part in parts:
        if _NO.search(part):
            # "No, Genie is in the app": a bare no carries over nothing
            on = not (_TURNS.search(part) or _is_bare(part))
            out.append(False)
        else:
            on = on and not (_CLAUSE.match(part) or _SUBJECT.match(part) or _TURNS.search(part))
            out.append(on)
    return out


def _denied(fact_id: str, parts: Sequence[str]) -> list[bool]:
    """Which parts plainly say no about exactly this thing: with their own word of denial, or as a
    part of a list that a no carries over."""
    def carried(part: str) -> bool:
        # "connect with JDBC", "read through the Iceberg REST catalog". Not a name first and then
        # more: that is what the part is about, "Genie answers questions"
        name = NAMES[fact_id].search(part)
        return bool(name) and (name.start() > 0 or not part[name.end():].strip(" ,.")) and not (
            _LIMIT.search(part[name.end():]) or _TURNS.search(part))

    return [_denies(fact_id, p) or (c and carried(p)) for p, c in zip(parts, _carried(parts),
                                                                      strict=True)]


def _names_another(fact_id: str, part: str) -> bool:
    return any(NAMES[f].search(part) or hints_at(f, part) for f in NAMES if f != fact_id)


def denies(fact_id: str, sentence: str) -> bool:
    """A part of it is plainly a no about exactly this thing."""
    return any(_denied(fact_id, _parts(sentence)))


def is_no(fact_id: str, message: Sequence[str], quoted: Collection[int], *, asked: bool) -> bool:
    """``message``: all its sentences. ``quoted``: which of them the quote touches. ``asked``: the
    question just before was about this thing, so "No" is enough."""
    parts = [_parts(s) for s in message]
    denied = [_denied(fact_id, p) for p in parts]
    # Parts of a list that a no carries over, or with their own no: a no about another thing
    negated = [[c or bool(_NO.search(p)) for p, c in zip(ps, _carried(ps), strict=True)]
               for ps in parts]
    if any(s.rstrip().endswith("?") for s in message) or not any(
        denied[i][j] or (asked and _is_bare(p)) for i in quoted for j, p in enumerate(parts[i])
    ):
        return False
    # Who uses JDBC uses SQL, so "we don't use SQL. We use JDBC" is no no to SQL
    same = [fact_id, *(f for f, other in FOLLOWS_YES.items() if other == fact_id)]

    # What limits a no comes after it. In the answer to its question it can also come first
    first = 0 if asked else min(i for i in quoted if any(denied[i]))

    def is_fine(part: str, after: bool, denies: bool, negated: bool) -> bool:
        if denies or _is_bare(part):
            return True
        if NAMES[fact_id].search(part):
            return False
        if _is_denial(part):  # about something else, and not "not in the API"
            return not re.match(r"(?:not|never|none)\b", part)
        if any(hints_at(f, part) for f in same):
            return False
        # A no about another thing that it names, in a list of noes: "it is not a guardrail that
        # Databricks calls". Its words describe that thing
        if negated and _names_another(fact_id, part) and not _TURNS.search(part):
            return not re.match(r"(?:not|never|none)\b", part)
        if any(n.fullmatch(part.removesuffix(" yes")) for n in NAMES.values()):
            return True  # "SQL yes, Genie no"
        if asked and re.fullmatch(r"[\w-]+(?: [\w-]+)?", part) and part not in _POLITE:
            return False  # "No, admins"
        return not after or not (
            _SIGN.search(part) or (fact_id == "uses_genie" and _ASKING.search(part)))

    return all(is_fine(p, i >= first, denied[i][j], negated[i][j])
               for i, sentence in enumerate(parts) for j, p in enumerate(sentence))


_TODAY_WORDS = re.compile(rf"\b(?:{_TODAY})\b,?", re.I)


def about_today(fact_id: str, message: Sequence[str], quoted: Collection[int], *, asked: bool
                ) -> bool:
    """Only its words about today keep it from the strict test, also in another sentence of the
    reply: "No, for now none of the answers come from Genie. We don't show Genie answers." Then the
    second reader decides, as for "We don't use Genie yet". Arguments as for ``is_no``."""
    bare = [" ".join(_TODAY_WORDS.sub(" ", s).split()).strip(" ,;") for s in message]
    return bare != list(message) and is_no(fact_id, bare, quoted, asked=asked)


def takes_back(fact_id: str, message: Sequence[str]) -> bool:
    """A newer message opens a no: it names the thing in another way."""
    return any(NAMES[fact_id].search(p) and not no
               for s in message for p, no in zip(_parts(s), _denied(fact_id, _parts(s)),
                                                 strict=True))


def only_others(fact_id: str, message: Sequence[str], others: Collection[str]) -> bool:
    """Asked about several things, all of the reply is about the others: "Only SQL"."""
    text = " ".join(message)
    return _names_any(text, others) and not hints_at(fact_id, text) and not any(
        _SIGN.search(re.sub(r"\b(?:only|just)\b", "", p)) or _NO.search(p)
        for s in message for p in _parts(s))
