"""The fixed words of the interview (#568). Pure data and matching: no database, no model.

A hint only means "ask, do not list", so the hints are wider than the words that the page takes as
a yes (``WORDS`` in ``frontend/src/validation/questions.ts``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Literal

# What stands in "Just confirming: your app does not do these things". The longest list, that of a
# connected product, has 26 lines, so each is a few words
LIST_WORDS: Mapping[str, str] = {
    "uses_sql": "Run SQL on Databricks",
    "uses_api": "Call Databricks APIs, SDKs or the CLI",
    "uses_jdbc": "Connect with JDBC",
    "uses_lakebase": "Use Lakebase",
    "uses_iceberg": "Read or write tables through the Iceberg REST Catalog",
    "is_embedded": "Run inside another partner's platform, or host another partner's product",
    "has_users": "Let people sign in to Databricks",
    "runs_unattended": "Connect on its own, with no person signed in",
    "touches_data": "Read, write or manage data in Databricks",
    "writes_data": "Load data into Databricks",
    "stages_files": "Put files in a staging area",
    "has_connector_list": "Let people pick a connector or data source from a list",
    "uses_genie": "Show answers from Genie",
    "uses_genie_one": "Use Genie One",
    "is_agent": "Act as an AI agent, or chat for its users",
    "is_guardrail": "Act as a guardrail that Databricks calls to allow or deny a request",
    "is_bi": "Show dashboards or reports (BI)",
    "runs_python": "Run its users' Python on Databricks",
    "uses_metric_views": "Read Unity Catalog metric views",
    "is_transform": "Transform data in Databricks",
    "is_reverse_etl": "Move data from Databricks to other systems",
    "is_orchestrator": "Start or schedule Databricks jobs",
    "is_catalog": "Offer a data catalog or data lineage",
    "is_observability": "Monitor costs, jobs or data quality",
    "is_data_security": "Manage who may see which data",
    "is_data_privacy": "Encrypt or tokenize data",
    "embeds_sharing": "Let its customers share data with OpenSharing",
}

LIST_GROUPS: Mapping[str, tuple[str, ...]] = {
    "People and AI": (
        "has_users", "uses_genie", "uses_genie_one", "is_agent", "is_guardrail", "is_bi",
    ),
    "Data": (
        "touches_data", "writes_data", "stages_files", "is_transform", "is_reverse_etl",
        "uses_metric_views", "is_catalog", "embeds_sharing",
    ),
    "How it connects": (
        "uses_sql", "uses_api", "uses_jdbc", "uses_lakebase", "uses_iceberg", "runs_unattended",
        "is_embedded", "has_connector_list",
    ),
    "Running and protecting": (
        "runs_python", "is_orchestrator", "is_observability", "is_data_security",
        "is_data_privacy",
    ),
}

# A no to the second is a no to the first
FOLLOWS_NO: Mapping[str, str] = {"uses_genie_one": "uses_genie"}
# A yes to the first is a yes to the second
FOLLOWS_YES: Mapping[str, str] = {
    "writes_data": "touches_data",
    "stages_files": "touches_data",
    "is_transform": "touches_data",
    "is_reverse_etl": "touches_data",
    "uses_iceberg": "touches_data",
    "uses_metric_views": "touches_data",
    "uses_jdbc": "uses_sql",
    "uses_genie_one": "uses_genie",
}
# Every product does at least one of each. Without one yes, nobody can tell which
ONE_OF: tuple[tuple[str, ...], ...] = (
    ("uses_sql", "uses_api", "uses_jdbc", "uses_lakebase", "uses_iceberg"),
    ("has_users", "runs_unattended"),
    ("touches_data",),
)

# On text from ``plain``: lower case, plain marks
_HINTS: Mapping[str, re.Pattern[str]] = {
    fact: re.compile(rf"\b(?:{words})\b") for fact, words in {
        "uses_sql": r"sql|quer(?:y|ies|ied|ying)|warehouses?|odbc|drivers?",
        "uses_api": r"(?:rest )?apis?(?![ -](?:keys?|tokens?|secrets?)\b)|rest endpoints?"
        r"|endpoints?|sdks?|cli",
        "uses_jdbc": r"jdbc|drivers?",
        "uses_lakebase": r"lakebase|postgres(?:ql)?|oltp",
        "uses_iceberg": r"iceberg",
        "is_embedded": r"embed(?:s|ded|ding)?|(?:inside|within) (?:another|other)|plug-?ins?"
        r"|add-?ons?|hosts? (?:another|other)|another partner(?:'s)?",
        "has_users": r"sign(?:s|ed|ing)?[ -](?:in|on)|log(?:s|ged|ging)?[ -]?(?:in|on)|logins?|sso"
        r"|oauth|u2m|per[ -]user|on behalf of|own (?:databricks )?(?:account|identity|login)s?",
        "runs_unattended": r"service (?:principal|account)s?|m2m|unattended|headless|schedul\w+"
        r"|overnight|nightly|hourly|daily|weekly"
        r"|(?:every|each) (?:[\w-]+ )?(?:second|minute|hour|day|night|morning|week|month)s?"
        r"|(?:in the )?background|continuous(?:ly)?|automatic(?:ally)?|cron"
        r"|(?:on|by) (?:its own|itself)|own account"
        r"|(?:with )?no (?:person|user|human|one)|nobody"
        r"|without (?:an?y? ?)?(?:person|people|user|users|human|one|anyone|anybody)",
        "touches_data": r"data(?:sets?)?|tables?|catalogs?|schemas?|volumes?|delta|lakehouse|rows?"
        r"|columns?|records?|files?",
        "writes_data": r"load(?:s|ed|ing)?|ingest\w*|writ(?:e|es|ing|ten)|imports?|inserts?"
        r"|upserts?|copy into|land(?:s|ed|ing)?|sync(?:s|ed|ing|hroni[sz]\w+)?|etl|elt|stor(?:e|es"
        r"|ed|ing)|sav(?:e|es|ed|ing)|replicat\w+|cdc|stream(?:s|ed|ing)?"
        r"|creat(?:e|es|ed|ing) (?:[\w-]+ ){0,2}tables?",
        "stages_files": r"stag(?:e|es|ed|ing)|files?|volumes?|buckets?|s3|blobs?|uploads?|parquet"
        r"|csvs?|land(?:s|ed|ing)?",
        "has_connector_list": r"(?<!sql )(?<!python )connectors?|data sources?|galler(?:y|ies)",
        "uses_genie": r"genie",
        "uses_genie_one": r"genie one",
        "is_agent": r"(?<!user[ -])agents?|agentic|chat(?:s|bots?)?|assistants?|co-?pilots?"
        r"|conversational|llms?|natural language",
        "is_guardrail": r"guard-?rails?|allows? or den(?:y|ies)|moderat\w+|prompt injections?"
        r"|blocks? (?:[\w-]+ ){0,2}(?:prompts?|requests?)",
        "is_bi": r"dashboards?|charts?|graphs?|visuali[sz]\w+|visuals?|report(?:s|ing)?|bi"
        r"|analytics",
        # Not what their own program uses: "the SQL connector for Python"
        "runs_python": r"(?<!connector for )(?<!sdk for )(?<!driver for )python"
        r"(?! (?:sql )?(?:connector|sdk|driver)s?\b)|pyspark|notebooks?|udfs?",
        "uses_metric_views": r"metrics?(?: views?)?|semantic (?:layer|model)s?|kpis?",
        "is_transform": r"transform\w*|clean(?:s|ed|ing|ses?)?|enrich\w*|aggregat\w+|dedup\w*|dbt"
        r"|etl|elt|join(?:s|ed|ing)?|materiali[sz]\w+",
        "is_reverse_etl": r"reverse etl|activat\w+|(?:from|out of) (?:the |your )?(?:databricks"
        r"|lakehouse|delta|unity catalog)|exports?|(?:syncs?|writes?|push(?:es)?) back"
        r"|(?:to|into) other systems",
        "is_orchestrator": r"orchestrat\w+|jobs?|workflows?|dags?|airflow",
        "is_catalog": r"(?<!unity )(?<!rest )catalogs?|lineage|metadata|glossar(?:y|ies)",
        "is_observability": r"monitor\w*|observab\w+|costs?|spend(?:ing)?|data quality|anomal\w+"
        r"|freshness",
        "is_data_security": r"row filters?|column masks?|access (?:control|polic(?:y|ies)|rights?"
        r"|rules?)|permissions?|polic(?:y|ies)|entitlements?|who (?:may|can) (?:see|access|read)",
        "is_data_privacy": r"encrypt\w*|tokeni[sz]\w+|(?:by|for|into) tokens"
        r"|mask(?:s|ed|ing)?|anonymi[sz]\w+"
        r"|pseudonymi[sz]\w+|redact\w*|pii|privacy|de-?identif\w+",
        "embeds_sharing": r"opensharing|shar(?:e|es|ed|ing)",
    }.items()
}

_DATA = r"(?:[\w']+ )?(?:data|rows|tables)"


def _start_of(line: str) -> str:
    start = re.split(r", | \(", line.lower())[0]
    return f"{re.escape(start)}|" if " " in start else ""  # not "read" alone


# The thing itself: the start of its line in the list, or what people call it. Narrower than the
# hints: no "SQL Server", "Jobs API", "User-Agent" or "Unity Catalog"
NAMES: Mapping[str, re.Pattern[str]] = {
    fact: re.compile(rf"(?<![\w-])(?:{_start_of(LIST_WORDS[fact])}{words})(?![\w-])")
    for fact, words in {
        "uses_sql": r"sql(?! server)",
        "uses_api": r"(?<!jobs )apis?|sdks?|cli",
        "uses_jdbc": r"jdbc",
        "uses_lakebase": r"lakebase",
        "uses_iceberg": r"iceberg(?: rest)?(?: catalog)?",
        "is_embedded": r"(?:embedded )?(?:in|inside) (?:any ?|an)?(?:other|one else's) (?:[\w']+ )?"
        r"(?:platform|product)s?|embedded",
        "has_users": r"(?:sign|logg?)(?:s|ed|ing)?[ -]?in|logins?",
        "runs_unattended": r"unattended|(?:on|by) its(?: own|elf)"
        r"|without an? (?:[\w-]+ )?(?:person|user)",
        "touches_data": rf"(?:touch|access|read|store|manage)(?:es|s)? {_DATA}",
        "writes_data": rf"(?:load|ingest|write|import)s? {_DATA}"
        r"|(?:writes?|written) (?:back )?to (?:databricks|the lakehouse)",
        "stages_files": r"stages? (?:any )?files|staged files|staging(?: area)?|put (?:any )?files",
        "has_connector_list": r"list of (?:connectors|sources)(?: to (?:pick|choose) from)?"
        r"|pick a connector|connector (?:list|gallery|page)",
        "uses_genie": r"(?:answers from )?genie(?! one\b)",
        "uses_genie_one": r"genie one",
        "is_agent": r"ai(?: agents?)?|(?<!user-)(?<!user )agents?|chat(?: ?bots?)?",
        "is_guardrail": r"guard-?rails?",
        "is_bi": r"dashboards?|report(?:s|ing)?|bi",
        "runs_python": r"python(?: code)?",
        "uses_metric_views": r"metric views?",
        "is_transform": rf"transforms? {_DATA}|transformations?",
        "is_reverse_etl": rf"reverse etl|(?:move|export|send|sync)s? {_DATA} (?:out of|from)"
        r" databricks(?: to other systems)?",
        "is_orchestrator": r"jobs?",
        "is_catalog": r"(?:data )?(?<!unity )(?<!rest )catalogs?|lineage",
        "is_observability": r"monitor(?:s|ing)?|observability",
        "is_data_security": r"access management|manages? (?:(?:data )?access|permissions)"
        r"|who (?:can|may) (?:see|access)",
        "is_data_privacy": r"encrypt(?:s|ion)?|tokeni[sz](?:es?|ation)",
        "embeds_sharing": r"opensharing|(?:delta )?sharing",
    }.items()
}

_IT = r"(?:it|the (?:app|product|connector|integration))"
_WITH = r"(?:with|through|over|via|using) (?:the )?"
_SOME = r"[\w' -]{1,40}"
_ABOUT = r"(?: about [\w' -]{1,80})?"


def _answers(name: str) -> str:
    return (
        rf"(?:{name} (?:answers|replies)(?: (?:a|the|another) (?:[\w-]+ )?question)?"
        rf"|(?:a|the) (?:user|person|presenter|customer) asks {name} (?:a|the|another) question"
        rf"|{_IT} shows (?:an|the) answer from {name}){_ABOUT}")


def _connects(name: str) -> str:
    return (
        rf"{_IT} connects to (?:databricks|(?:a|the) (?:databricks )?(?:sql )?warehouse)"
        rf" {_WITH}(?:databricks )?{name}(?: driver)?")


# Per question the name of the thing, which can mean nothing else, and the whole sentences that say
# plainly that the demo shows it. For the line "The partner says No, and the demo seems to show it":
# rather none than one against an honest partner. Add no "dashboard", "API" or "agent" here
SHOWN: Mapping[str, tuple[re.Pattern[str], re.Pattern[str]]] = {
    fact: (re.compile(rf"\b(?:{name})\b"), re.compile(sentence))
    for fact, (name, sentence) in {
        "uses_genie": (r"genie(?! one\b)", _answers("genie")),
        "uses_genie_one": (r"genie one", _answers("genie one")),
        "uses_lakebase": (
            r"lakebase",
            rf"{_IT} (?:(?:stores|keeps|saves) {_SOME} in|reads {_SOME} from) lakebase"),
        "uses_jdbc": (r"jdbc", _connects("jdbc")),
        "uses_sql": (r"odbc", _connects("odbc")),
        # Not every Iceberg table: the question is about this catalog
        "uses_iceberg": (
            r"iceberg", rf"{_IT} (?:reads|writes) {_SOME} {_WITH}(?:unity catalog )?"
            r"iceberg rest catalog"),
        "uses_metric_views": (
            r"metric views?", rf"{_IT} (?:reads|queries) (?:(?:a|the) )?(?:unity catalog )?"
            rf"metric views?{_ABOUT}"),
        "embeds_sharing": (
            r"opensharing|delta sharing",
            rf"(?:{_IT}|(?:a|the) customer) shares {_SOME} {_WITH}(?:opensharing|delta sharing)"),
    }.items()
}
# Beside ``half_no``, in the other sentences of the moment. It need not be complete: a sentence that
# names the thing has to be one of the above
SWITCHED_OFF = re.compile(r"\b(?:off|disabled|absent|skip(?:s|ped)?|replace[sd]?)\b")

_SAYS_NO = re.compile(
    r"\b(?:no(?![ -](?:code|matter|problem|doubt)\b)|not(?! (?:only|just)\b)|never|none|nobody"
    r"|nothing|nope|nah|neither|nor|cannot|without|avoids?|instead|rather|unlike|unsupported"
    r"|dropped|removed|stopped|deprecated|discontinued"
    r"|(?:do|does|did|is|are|was|has|have|ca|wo|would|should)nt)\b|n't\b"
)
_ONLY_MAYBE = re.compile(
    r"\b(?:except(?:ions?|ing)?|apart from|other than|unless|if|plan(?:s|ned|ning)?|future|soon"
    r"|later|roadmap|may|maybe|might|could|perhaps|possibly|probably|depends|optional(?:ly)?"
    r"|unsure|not (?:sure|certain)|no idea|(?:do not|don't|dont|not) know|i (?:think|guess)"
    r"|(?:far as|that) i know|my knowledge)\b"
)
# A limit, which ``_ONLY_MAYBE`` does not have: a yes can have one
_ONLY_THERE = re.compile(
    # "No, only metadata" names what it does do
    r"(?:^|[,;:.-] ?)(?:only|just)\b"
    r"|\b(?:(?:only|just) (?:for|in|on|by|with|when|during)|most(?:ly)?|usually|normally|generally"
    r"|but|however|until|by default|believe)\b"
)
_BARE_NO = re.compile(
    r"(?:no|nope|nah|never|not at all|not really)"
    r"(?:,? (?:we|it|they) (?:[a-z]+n't|do not|does not))?"
)
# The twin of ``_BARE_NO``
_BARE_YES = re.compile(
    r"(?:yes|yeah|yep|yup|sure|correct|right|exactly|absolutely|definitely|indeed|of course"
    r"|that's right)(?:,? (?:we|it|they) (?:do|does|did|is|are|have|has|can))?"
    r"|(?:we|it|they) (?:do|does|did|is|are|have|has|can)"
)
# A reply that only thanks, acknowledges, praises or tells the agent to go on. "Yes", "right" and
# "sure" are no such words: they are a yes (``_BARE_YES``)
_ACKNOWLEDGES = re.compile(
    r"(?:(?:thanks|thank you|ok(?:ay)?|great|perfect|cool|nice|good|fine|awesome|excellent"
    r"|wonderful|lovely|brilliant|got it|understood|noted|sounds|makes sense|all right|alright"
    r"|go on|go ahead|carry on|keep going|continue|next|proceed|please|question|point|one|idea"
    r"|that's|that is|this is|a|an|the|so|very|really|much|lot|for|asking|that)\b[ ,.!:;-]*)+"
)
_DO_NOT_KNOW = re.compile(r"\b(?:(?:do not|don't|dont) know|not (?:sure|certain)|no idea|unsure)\b")
_MARKS = str.maketrans("‘’‚‛′`´“”„‟″«»‐‑‒–—−", "'''''''\"\"\"\"\"\"\"------")


def plain(text: str) -> str:
    """Lower case, with plain quote marks, dashes and spaces and no invisible characters. A line
    break stays one only before a new paragraph, bullet or sentence: the others are wrapping."""
    text = unicodedata.normalize("NFKC", text).translate(_MARKS)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    out = ""
    for line in lines:
        new = not line or not out or out.endswith("\n") or not line[0].islower()
        out = out.rstrip("\n") + ("\n" if new and out else " " if out else "") + line
    return out.strip().lower()


def hints_at(fact_id: str, sentence: str) -> bool:
    """Something in it can be about this. ``sentence`` is from ``plain``."""
    return fact_id in _HINTS and _HINTS[fact_id].search(sentence) is not None


def hint_in(fact_id: str, text: str) -> str | None:
    """The first word in ``text`` that hints at this question, in lower case."""
    found = _HINTS[fact_id].search(plain(text)) if fact_id in _HINTS else None
    return found.group() if found else None


def no_or_unknown(sentence: str) -> bool:
    """The whole answer is a no, or that they do not know."""
    text = plain(sentence).strip(" .,;:!?")
    return bool(_BARE_NO.fullmatch(text) or _DO_NOT_KNOW.search(text))


def bare_answer(text: str) -> Literal["yes", "no"] | None:
    """The whole reply is a plain yes or a plain no: "Yes, we do.", "No." ``text`` is from
    ``plain``."""
    text = plain(text).strip()
    if text.rstrip(" .!\"')").endswith("?"):
        return None  # "Yes?" asks back
    text = text.strip(" .,;:!\"'")
    return "yes" if _BARE_YES.fullmatch(text) else "no" if _BARE_NO.fullmatch(text) else None


def only_acknowledges(text: str) -> bool:
    """It answers nothing: "ok thanks", "Great question!", "Sounds good, go on". ``text`` is from
    ``plain``."""
    return _ACKNOWLEDGES.fullmatch(text.strip()) is not None


def says_no(sentence: str) -> bool:
    """It has a word of denial, and none of an exception, a limit or a doubt. "Not now" is a no: the
    question is what the product does today. "Not sure" is none. Whether it is a no
    to this thing is for the second reader."""
    text = plain(sentence)
    return bool(_SAYS_NO.search(text)) and not (
        _ONLY_MAYBE.search(text) or _ONLY_THERE.search(text) or text.rstrip().endswith("?"))


def half_no(sentence: str, fact_id: str | None = None) -> bool:
    """It says no, or only maybe. With a fact, a no inside its own hint does not count: "with no
    person signed in" is a yes to running unattended."""
    text = plain(sentence)
    if fact_id in _HINTS:
        text = _HINTS[fact_id].sub("", text)
    return bool(_SAYS_NO.search(text) or _ONLY_MAYBE.search(text))
