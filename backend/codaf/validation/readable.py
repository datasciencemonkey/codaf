"""The two pages of a package that a person reads (#450): plain offline HTML, made by fixed code.

``read-first.html`` has the evidence and the partner's words. ``app-results.html`` has what the app
made of them, its statuses and score, so that a reviewer can look for themselves first.

* **Everything on them is from the manifest.** This module may import nothing that could read a
  file, the record or a model. Every field is named here on purpose: one that is not named is not
  shown.
* **All text in a manifest is hostile**: it is from the partner, from file names and from models.
  Only ``_text`` puts it on a page. There are no links, scripts, pictures or forms at all, and the
  page forbids them to itself.
* **The approved hash covers the pages**, because the manifest names each with its SHA-256. A page
  that was approved is made again when it is sent. So an update that only changes the words here
  must keep the old layout in ``LAYOUTS`` and add the new one under the next number (#485).
* **One thing is not in the manifest:** what the checklist it names says about its questions and
  items (``Terms``).
* **``summary`` is what matters, first (#508).** The page and the approval screen both show what it
  returns, word for word, so they cannot differ.
"""

from __future__ import annotations

import base64
import hashlib
import html
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any, Final, NamedTuple

Row = dict[str, Any]



class Terms(NamedTuple):
    """What the checklist that a manifest names says. That version is never edited, so a page can
    be made from it again."""

    questions: Mapping[str, str] = {}  # the words of its yes or no questions, by id
    applies_when: Mapping[str, Sequence[str]] = {}  # the questions that decide on an item
    proof: Mapping[str, Sequence[Sequence[str]]] = {}  # the kinds of proof an item asks for
    is_draft: bool = False
    not_scored: Collection[str] = ()  # the items that only the partner can confirm


EVIDENCE_PAGE: Final = "read-first.html"
RESULTS_PAGE: Final = "app-results.html"

_TRACKS: Final = {
    "connected_isv": "Connected product", "built_on": "Built on Databricks",
    "delta_sharing": "Data sharing", "mcpm": "MCP server",
}
_KINDS: Final = {"demo": "Demo", "diagram": "Diagram", "other": "Document"}
_FROM: Final = {
    "demo": "Demo", "document": "Document", "diagram": "Diagram", "log": "Logs", "repo": "Code",
}
_SAYS: Final = {
    "supports": "shows it", "contradicts": "speaks against it", "not_found": "does not show it",
}
_STATUS: Final = {
    "failed": "Evidence speaks against it",
    "conflict": "The evidence disagrees",
    "open": "Nothing shown",
    "unclear": "The app looked and did not find it",
    "shown": "Seen, but it needs another kind of proof",
    "partly": "Partly shown",
    "claimed": "Only the partner's word",
    "verified": "Evidence found",
    "not_applicable": "Does not apply, by the partner's answer",
    "databricks": "For Databricks to check",
}

# --- Hostile text -----------------------------------------------------------------------------

# Characters that hide, or that turn the text after them around. The same list as the app's screens
# (``approvalText.ts``), with what cannot be written to a file or is no character at all.
_HIDDEN: Final = (
    (0x00, 0x08), (0x0B, 0x1F), (0x7F, 0x9F), (0xAD, 0xAD), (0x34F, 0x34F), (0x61C, 0x61C),
    (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x200B, 0x200F), (0x2028, 0x202E),
    (0x2060, 0x206F), (0x3164, 0x3164), (0xD800, 0xDFFF), (0xFDD0, 0xFDEF), (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFFB), (0xFFFE, 0xFFFF), (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
)
_JOINERS: Final = "\u200c\u200d"
_KEYCAP: Final = "\u20e3"


_HIDDEN_CHAR: Final = re.compile(
    "[" + "".join(f"{chr(low)}-{chr(high)}" for low, high in _HIDDEN) + "]"
)


def _belongs(before: str, char: str, after: str) -> bool:
    """Some scripts and emoji are written with a joiner, and an emoji with the sign that asks for
    its picture. Never next to Latin letters, and never two in a row."""
    def is_written(other: str) -> bool:
        return other > "\u02ff" and not _HIDDEN_CHAR.match(other)

    if char in _JOINERS:
        return (is_written(before) or before == "\ufe0f") and is_written(after)
    return char == "\ufe0f" and (is_written(before) or after == _KEYCAP)


def _visible(value: Any) -> str:
    """The text with what would hide in it shown as its code."""
    def show(found: re.Match[str]) -> str:
        text, at, char = found.string, found.start(), found.group()
        belongs = _belongs(text[max(at - 1, 0):at], char, text[at + 1:at + 2])
        return char if belongs else f"U+{ord(char):04X}"

    return _HIDDEN_CHAR.sub(show, str(value))


def _text(value: Any) -> str:
    """The only way for a value of the manifest onto a page. What would hide shows as its code."""
    return html.escape(_visible(value), quote=True)


def _name(value: Any) -> str:
    """A value within a sentence: text that runs from right to left does not move what is around."""
    return f"<bdi>{_text(value)}</bdi>"


def _marked(value: Any) -> str:
    """The partner's words or the name of a file, within a sentence or alone, in a box of its own.
    Whatever it says and whatever quotation marks it has, it cannot read as the app's words."""
    return f"<q>{_name(value)}</q>"


def _words(value: Any, whose: str) -> str:
    """Somebody's own words, in a box that says whose they are."""
    return f'<blockquote><p dir="auto">{_text(value)}</p><footer>{whose}</footer></blockquote>'


# --- Pieces -----------------------------------------------------------------------------------

PARTNER = "The partner's words"
READER = "Written by the app's reader, a model"
EITHER = "By the app's reader or by the partner. It was not kept which"


def _clock(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60}:{whole % 60:02}"


def _times(moments: Iterable[Row]) -> str:
    return ", ".join(
        _clock(m["start_s"]) + (f" to {_clock(m['end_s'])}" if m["end_s"] is not None else "")
        for m in moments
    )


def _size(count: int) -> str:
    return "under 0.1 MB" if count < 100_000 else f"{count / 1_000_000:.1f} MB"


def _list(rows: Iterable[str]) -> str:
    items = "".join(f"<li>{row}</li>" for row in rows)
    return f"<ul>{items}</ul>" if items else "<p>None.</p>"


def _table(head: Sequence[str], rows: Iterable[Iterable[str]]) -> str:
    """On a narrow screen each cell is a line of its own, under the name of its column."""
    body = "".join(
        "<tr>" + "".join(
            f'<td data-of="{name}">{cell}</td>' for name, cell in zip(head, row, strict=True)
        ) + "</tr>" for row in rows
    )
    top = "".join(f'<th scope="col">{cell}</th>' for cell in head)
    return (
        f"<table><thead><tr>{top}</tr></thead><tbody>{body}</tbody></table>"
        if body else "<p>None.</p>"
    )


def _section(title: str, *parts: str) -> str:
    return f"<section><h2>{title}</h2>{''.join(parts)}</section>"


def _note(text: str) -> str:
    return f'<p class="note">{text}</p>'


def _from(row: Row) -> str:
    """Which earlier check it is from, for what this one did not look at again (#451)."""
    return _text(_origin(row))


def _origin(row: Row) -> str:
    """The same, and the commit if it is not the code of now that says it (#560)."""
    found = [text.format(row[name]) for name, text in (
        ("commit_sha", "commit {}, the last code that was read"),
        ("from_check", "from check {}")) if name in row]
    return f" ({', '.join(found)})" if found else ""


class _Names:
    """What the manifest calls its files and items, and the checklist its questions, by id."""

    def __init__(
        self, manifest: Row, asked: Mapping[str, str], said: Callable[[Any], str] = _name
    ) -> None:
        self._asked, self._said = asked, said
        self._files = {f["file_id"]: f["name"] for f in manifest["files"]}
        self._gone = {f["file_id"]: f["name"] for f in manifest["withdrawn_files"]}
        self._items = {i["id"]: i for i in manifest["items"]}

    def has(self, file_id: str | None) -> bool:
        return file_id in self._files

    def file(self, file_id: str | None) -> str:
        if file_id in self._files:
            return self._said(self._files[file_id])
        if file_id in self._gone:
            return f"{self._said(self._gone[file_id])}, which the partner withdrew"
        return "a file that is not in this package"

    def question(self, fact_id: str) -> str:
        """In words, with the id, which is what the manifest has."""
        words = self._asked.get(fact_id)
        return f"{_name(words)} ({_name(fact_id)})" if words else _name(fact_id)

    def item(self, item_id: str) -> str:
        item = self._items.get(item_id)
        if item is None:
            return f"{_name(item_id)}, which is not on this checklist"
        return self.of(item)

    @staticmethod
    def of(item: Row) -> str:
        """An item, by its title if there is one."""
        must = " <strong>Must have</strong>" if item["must_pass"] else ""
        return _name(item["title"] or item["id"]) + must

    def place(self, evidence: Row) -> str:
        """Where a piece of evidence is: its source, its file and its times."""
        file_id, moments = evidence.get("file_id"), evidence.get("moments")
        return (
            _FROM.get(evidence["source"], _name(evidence["source"]))
            + (f": {self.file(file_id)}" if file_id else "")
            + (f", at {_times(moments)}" if moments else "") + _from(evidence)
        )

    def word_on(self, item: Row) -> str:
        """From layout 3 on: that the partner says so, beside what the app saw."""
        return ""

    def point(self, point: Row) -> str:
        """Where a point is in a demo."""
        clip = (
            "a clip that the partner withdrew" if point["clip_withdrawn"]
            else self.file(point["file_id"]) if point["file_id"] else None
        )
        if point["start_s"] is None:
            return _note(f"In {clip}" if clip else "Not in a demo")
        return _note(f"At {_clock(point['start_s'])}" + (f" in {clip}" if clip else ""))


def _reworded(evidence: Row) -> str:
    """Found with another description, and not compared again since (#514). From layout 3 on."""
    return (
        " (found before the description was changed)"
        if evidence.get("found_before_rewording") else "")


class _NamesOf3(_Names):
    def __init__(self, manifest: Row, *given: Any) -> None:
        super().__init__(manifest, *given)
        self._claimed = {c["item_id"] for c in manifest["claims"]}

    def place(self, evidence: Row) -> str:
        return super().place(evidence) + _reworded(evidence)

    def word_on(self, item: Row) -> str:
        said = item["id"] in self._claimed and item["status"] not in (
            "claimed", "not_applicable", "databricks")
        return _note("The partner says that the product does this") if said else ""


# --- The page to read first --------------------------------------------------------------------


def _points(manifest: Row, names: _Names) -> str:
    rows = []
    for p in manifest["points"]:
        said = p["title"] + (f"\n{p['detail']}" if p["detail"] else "")
        whose = (
            PARTNER if p["source"] == "partner" or p["edited"]
            else EITHER if p["edited"] is None else READER
        )
        rows.append(names.point(p) + _words(said, whose) + (
            _note("The partner reworded this. Before that it said:") + _words(p["read_as"], READER)
            if p["edited"] and p["read_as"] is not None else ""
        ))
    return _section(
        "What the demo shows",
        _note("Moments that the partner confirmed or added."), _list(rows),
    )


_ANSWERED: Final = {
    True: "The partner left this out.",
    False: "The partner withdrew the clip before answering this.",
    None: "The partner left this out, or withdrew the clip before answering. It was not kept"
          " which.",
}


def _left_out(manifest: Row, names: _Names) -> str:
    return _section(
        "Points that were left out",
        _note("What the app's reader saw in a demo, and is not among the points above."),
        _list(
            names.point(p) + (
                _words(p["read_as"], READER) if p["read_as"] is not None
                else _words(p["title"], EITHER)
            ) + _note(_ANSWERED[p["answered"]])
            for p in manifest["left_out_points"]
        ),
    )


def _not_answered(manifest: Row, names: _Names) -> str:
    """Seen by the reader alone: it must never read as the partner's word (#567)."""
    return _section(
        "Points that the partner did not answer",
        _list(
            names.point({**p, "clip_withdrawn": False}) + _words(p["read_as"], READER)
            + _note("Seen by the app. The partner did not say anything about it.")
            for p in manifest["points_not_answered"]
        ),
    )


def _assumed(item: Row, names: _Names) -> str:
    """No answer counts as a yes, so the item may be here for nothing (#455)."""
    asked = ", ".join(names.question(q) for q in item["unanswered"])
    return _note(f"It may not apply. Not answered: {asked}") if asked else ""


def _where_to_look(manifest: Row, names: _Names) -> str:
    rows = []
    for item in manifest["items"]:
        found = [e for e in item["evidence"] if e["observation"] != "not_found"]
        if found:
            rows.append([
                names.of(item) + _assumed(item, names), _list(names.place(e) for e in found)
            ])
    return _section(
        "Where to look, item by item",
        _note(
            "Files and times that say something about an item, for it or against it. What the app"
            f" made of them is in {RESULTS_PAGE}."
        ),
        _table(["Item", "Evidence"], rows),
    )


def _open_items(manifest: Row, names: _Names) -> str:
    def those(*statuses: str) -> str:
        return _list(
            names.of(i) + _assumed(i, names)
            for i in manifest["items"] if i["must_pass"] and i["status"] in statuses
        )

    return _section(
        "Must-have items that are open",
        _note("The app found nothing that shows these:"), those("open", "unclear"),
        _note("For these there is only the partner's word:"), those("claimed"),
        _note("For these there is something, but not every kind of proof that is asked for:"),
        those("shown", "partly"),
        _note("Something speaks against these. See \u201cWhat spoke against an item\u201d:"),
        those("conflict", "failed"),
        _note(
            "A must-have item that is not here has every kind of proof that is asked for, as the"
            " app counts it, or does not apply by the partner's answers."
        ),
    )


def _claims(manifest: Row, names: _Names) -> str:
    return _section(
        "Claims",
        _note("What the partner told the app. These are claims, not evidence."),
        _list(names.item(c["item_id"]) + _from(c) + _words(c["words"], PARTNER)
              for c in manifest["claims"]),
    )


def _against(manifest: Row, names: _Names) -> str:
    now = [
        f"{names.of(item)}: {names.place(e)}"
        for item in manifest["items"] for e in item["evidence"]
        if e["observation"] == "contradicts"
    ]
    before = [
        _FROM.get(e["source"], _name(e["source"]))
        + (f": {_name(e['name'])}" if e["name"] is not None else "")
        + ("" if e["name"] is None or names.has(e["file_id"]) else " (not in this package)")
        + (f", commit {_name(e['commit_sha'])}" if e["commit_sha"] else "")
        + f", in check {_text(e['check'])}. {_text(e['why'])}"
        + _list(
            names.of(i) + (f", at {_times(i['moments'])}" if i["moments"] else "")
            for i in e["items"]
        )
        for e in manifest["earlier_contradictions"]
    ]
    gone = [
        f"{_name(f['name'])}, {_KINDS.get(f['kind'], 'File')}, {_size(f['size_bytes'])}"
        + _list(names.item(i) for i in f["contradicted"])
        for f in manifest["withdrawn_files"]
    ]
    return _section(
        "What spoke against an item",
        "<h3>Now</h3>", _list(now),
        "<h3>Before, and it no longer counts</h3>", _list(before),
        "<h3>Files that the partner withdrew after that</h3>",
        _note("They are not in this package."), _list(gone),
    )


def _not_compared(manifest: Row, names: _Names) -> str:
    return _section(
        "What was not compared",
        _note("This could speak for or against the items under it. The app did not compare it."),
        _list(
            f"{names.place(n)}. {_text(n['why'])}" + _list(names.item(i) for i in n["item_ids"])
            for n in manifest["not_compared"]
        ),
    )


def _answers(manifest: Row, names: _Names) -> str:
    return _section(
        "Answers that decide which items apply",
        _note("From the partner. A question without an answer counts as a yes."),
        _table(["Question", "Answer", "Reason"], [
            [names.question(f["id"]), "Yes" if f["value"] else "No", _name(f["reason"] or "")]
            for f in manifest["facts"]
        ]),
    )


def _about(manifest: Row) -> str:
    checklist = manifest["checklist"] or {"id": "None", "sha256": ""}
    repeated = "First check" if manifest["origin"] == "first" else "Repeated check"
    facts = [
        ("Check", f"Number {_text(manifest['cycle_number'])}. {repeated}"),
        ("Checklist", f"{_name(checklist['id'])}<br>{_name(checklist['sha256'])}"),
        ("Commit", _name(manifest["commit_sha"] or "None")),
        ("Validation", _name(manifest["validation_id"])),
        ("Check id", _name(manifest["cycle_id"])),
        ("Package format", _name(manifest["format"])),
        ("App version", _name(manifest["app_version"])),
    ]
    prints = [
        *((f["name"], f["sha256"]) for f in manifest["files"]),
        *((f["name"], f["sha256"]) for f in manifest["withdrawn_files"]),
        *((e["name"], e["sha256"]) for e in manifest["earlier_contradictions"] if e["sha256"]),
    ]
    return _section(
        "About this package",
        _table(["What", "Value"], facts),
        "<h3>Fingerprints of the files (SHA-256)</h3>",
        _table(["File", "SHA-256"], [[_name(name), _name(sha256)] for name, sha256 in prints]),
        _note(
            "manifest.json has all of this for programs, and also what is in"
            f" {RESULTS_PAGE}."
        ),
    )


COPIED: Final = "Copied in by the partner, as a question from Databricks"


def _questions(manifest: Row) -> str:
    """Only if there are any: most packages answer none."""
    asked = manifest.get("questions_copied_by_partner")
    if not asked:
        return ""
    return _section(
        "Questions that this package answers",
        _note(
            "This is the partner's own copy of what they were asked. The app has no link to"
            " Databricks, so it cannot tell if these were the words."
        ),
        _list(
            (_name(q["title"] or q["item_id"]) if q["item_id"] else "Not about one item")
            + _note(f"Copied in after check {_text(q['after_check'])}")
            + _words(q["words"], COPIED)
            + (_note("The partner did not answer this in words.") if q["answer"] is None
               else _words(q["answer"], PARTNER))
            for q in asked
        ),
    )


def _nothing_new(manifest: Row) -> str:
    """One line, when all the evidence there is was found by an earlier check."""
    found = [e for item in manifest["items"] for e in item["evidence"]]
    if not found or not all("from_check" in e for e in found):
        return ""
    return _note(
        "In this check nothing was compared again: all evidence here was found by an earlier one."
    )


def _evidence_page(manifest: Row, asked: Mapping[str, str]) -> str:
    names = _Names(manifest, asked)
    return _page(
        manifest, "Evidence for a review by Databricks",
        _note(
            "The app PartyFact put this together for a Databricks partner engineer. It is no"
            " verdict: only the engineer decides."
        ),
        '<div class="order"><p><strong>Read this page and open the files first.</strong> Then open'
        f" {RESULTS_PAGE}. The app's own statuses and score are there, apart from this page, so"
        " that you can look at the evidence before you see what the app made of it.</p></div>",
        _nothing_new(manifest),
        _section(
            "Description",
            f"<p>{_name(_TRACKS.get(manifest['track'], manifest['track'] or 'No type'))}</p>",
            _words(manifest["expectations"] or "", PARTNER),
        ),
        _questions(manifest),
        _section("Files", _table(["Name", "Kind", "Size", "Where in this package"], [
            [_name(f["name"]), _KINDS.get(f["kind"], "File"), _size(f["size_bytes"]),
             _name(f["entry"])]
            for f in manifest["files"]
        ])),
        _points(manifest, names),
        _left_out(manifest, names),
        _where_to_look(manifest, names),
        _open_items(manifest, names),
        _claims(manifest, names),
        _against(manifest, names),
        _not_compared(manifest, names),
        _answers(manifest, names),
        _about(manifest),
    )


# --- The page to open after that ------------------------------------------------------------------


def _results_page(
    manifest: Row, asked: Mapping[str, str], said: Callable[[Any], str] = _name,
    style: str | None = None, names_of: type[_Names] = _Names, score: str | None = None,
) -> str:
    names = names_of(manifest, asked, said)
    rows = [
        [names.of(item) + _note(_name(item["id"])),
         _STATUS.get(item["status"], _name(item["status"])) + _assumed(item, names)
         + names.word_on(item),
         _list(
             f"{names.place(e)}: {_SAYS.get(e['observation'], _name(e['observation']))}"
             for e in item["evidence"]
         )]
        for item in manifest["items"]
    ]
    return _page(
        manifest, "What the app made of the evidence",
        '<div class="order"><p><strong>Open this after you have looked at the evidence'
        f" yourself.</strong> Start with {EVIDENCE_PAGE}, so that these results do not steer your"
        " first look.</p></div>",
        _note(
            "The app worked these out from the answers of its readers. Most of those are models,"
            " and they can be wrong. It is no verdict: only a Databricks partner engineer decides."
        ),
        _nothing_new(manifest),
        score or _section(
            "Score", f"<p>{_text(manifest['score'])} of 100</p>",
            _note("How complete the evidence is by the app's count. Claims add nothing to it."),
        ),
        _section("The checklist", _table(["Item", "Status", "What was looked at"], rows)),
        said=said, style=style,
    )


# As in ``status.py``, which this module may not import. A test holds the two together
_HALF_CREDITS: Final = {"verified": 2, "partly": 1}


def _score(manifest: Row, terms: Terms) -> str:
    """The score in its two parts (#567), from layout 3 on. What is shown is worked out from the
    items again, and the partner's word has the rest."""
    counted = [
        (3 if i["must_pass"] else 1, _HALF_CREDITS.get(i["status"], 0)) for i in manifest["items"]
        if i["status"] not in ("not_applicable", "databricks") and i["id"] not in terms.not_scored
    ]
    possible = sum(2 * weight for weight, _ in counted)
    shown = 100 * sum(weight * credit for weight, credit in counted) // possible if possible else 0
    return _section(
        "Score",
        f"<p>{_text(manifest['score'])} of 100: {shown} shown, {_text(manifest['score'] - shown)}"
        " by the partner's word.</p>",
        _note("How complete the evidence is by the app's count. What is shown earns all the points"
              " of an item, and the partner's word half of them."),
    )


# --- The frame ------------------------------------------------------------------------------------

_STYLE: Final = """
:root{color-scheme:light}
body{margin:0 auto;max-width:52rem;padding:2rem 1.25rem;color:#1b1f23;background:#fff;
font:1rem/1.5 system-ui,sans-serif;overflow-wrap:anywhere}
h1{font-size:1.75rem;line-height:1.2;margin:0 0 .25rem}
h2{font-size:1.25rem;margin:2.25rem 0 .5rem;padding-top:.75rem;border-top:1px solid #c9ced4}
h3{font-size:1rem;margin:1.25rem 0 .25rem}
p{margin:.25rem 0}
ul{margin:.25rem 0;padding-left:1.25rem}
li{margin:.4rem 0}
.note,footer{color:#4a5159;font-size:.875rem}
.order{border:2px solid #1b1f23;padding:.75rem 1rem;margin:1rem 0}
blockquote{margin:.4rem 0;padding:.4rem .9rem;background:#f3f5f7;border:1px solid #c9ced4;
overflow:hidden}
blockquote p{white-space:pre-wrap}
table{width:100%;table-layout:fixed;border-collapse:collapse;margin:.5rem 0}
th,td{text-align:left;vertical-align:top;padding:.4rem .75rem .4rem 0;
border-bottom:1px solid #dde1e5}
td ul{padding-left:1rem;margin:0}
@media screen and (max-width:40rem){thead{display:none}tr,td{display:block}
tr{padding:.4rem 0;border-bottom:1px solid #dde1e5}td{padding:.15rem 0;border:0}
td::before{content:attr(data-of);display:block;color:#4a5159;font-size:.875rem}}
@media print{body{max-width:none;padding:0;font-size:10.5pt}
h2,h3{break-after:avoid}li,tr,blockquote{break-inside:avoid}thead{display:table-header-group}}
"""


def _page(
    manifest: Row, title: str, *parts: str, said: Callable[[Any], str] = _name,
    style: str | None = None,
) -> str:
    # Never in a heading: a product can be called "Databricks has approved this"
    whose = _table(
        ["Product, as the partner calls it", "Company, as the partner calls it"],
        [[said(manifest["product_name"]), said(manifest["partner_name"])]],
    )
    return _frame(title, whose, style or _STYLE, *parts)


def _frame(title: str, whose: str, style: str, *parts: str) -> str:
    fingerprint = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src'
        f" 'sha256-{fingerprint}'; base-uri 'none'; form-action 'none'\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{title}</title><style>{style}</style></head>"
        f"<body><header><h1>{title}</h1>{whose}</header><main>{''.join(parts)}</main>"
        "</body></html>\n"
    )


# --- What matters, first (#508) ------------------------------------------------------------------

# What the kinds of ``partner_says_not_real`` look like. The words are on approved pages, so they
# are here and not taken from where the app looks for them
_LOOKS: Final = {
    "databricks_pat": "a Databricks token",
    "databricks_oauth_secret": "a Databricks OAuth secret",
    "github_token": "a GitHub token",
    "github_fine_grained": "a GitHub token",
    "aws_access_key": "an AWS access key",
    "private_key_pem": "a private key",
    "openai_or_anthropic_key": "an OpenAI or Anthropic key",
    "signed_token": "a sign-in token",
    "url_password": "a web or database address with a password in it",
    "labelled_password": "a password or a secret key",
    "labelled_token": "a token or a secret",
}
# ``compared.LOGS_NOT_SEARCHED``, which this module may not import. A test holds the two together
LOGS_NOT_SEARCHED: Final = "No SQL warehouse was running."
# How many entries of a list are shown before the rest is folded
SHOWN: Final = 4
# A reason or a name on the first screen. All of it is further down
_CUT: Final = 160
_PAPER: Final = frozenset({"document", "diagram"})
_NOW: Final = {
    "supports": "it shows ", "contradicts": "it speaks against ",
    "not_found": "it does not show ",
}


def _t(text: str) -> Row:
    """Words of this module."""
    return {"text": text, "kind": "text"}


def _n(text: Any) -> Row:
    """A name or words from the checklist or the record, not the partner's."""
    return {"text": _visible(text), "kind": "name"}


def _p(text: Any) -> Row:
    """The partner's words or the name of a file. The page and the screen put it in a box."""
    return {"text": _visible(text), "kind": "said"}


_MUST: Final[Row] = {"text": "Must have", "kind": "strong"}


def _short(text: Any) -> Row:
    """The partner's words, not longer than the first screen has room for."""
    whole = str(text or "")
    return _p(whole[:_CUT] + ("\u2026" if len(whole) > _CUT else ""))


def _joined(rows: Iterable[Sequence[Row]]) -> list[Row]:
    """Entries within a sentence. Titles have commas in them."""
    found: list[Row] = []
    for row in rows:
        found += [*([_t("; ")] if found else []), *row]
    return found


def _line(
    parts: Sequence[Row], under: Sequence[Sequence[Row]] = (), fold: str | None = None
) -> Row:
    """A sentence and the list under it. ``fold``: the list is folded, and this is on the fold."""
    return {"parts": list(parts), "under": [list(entry) for entry in under], "fold": fold}


def _lines(parts: Sequence[Row], under: Sequence[Sequence[Row]]) -> list[Row]:
    """The same with the first few shown, or nothing at all if there are none."""
    if not under:
        return []
    first = len(under) if len(under) <= SHOWN + 1 else SHOWN
    rest = under[first:]
    return [
        _line(parts, under[:first]),
        *([_line([], rest, f"and {len(rest)} more")] if rest else []),
    ]


_NONE: Final[Row] = _line([_t("None.")])


class _Digest:
    """The summary's rows, from the manifest and its checklist. They say what there is and where,
    with no score and none of the app's status words, and draw no conclusion from it."""

    def __init__(self, manifest: Row, terms: Terms) -> None:
        self.manifest, self.terms = manifest, terms
        self.items = {i["id"]: i for i in manifest["items"]}
        self.files = {f["file_id"]: f["name"] for f in manifest["files"]}
        self.kinds = {f["file_id"]: f["kind"] for f in manifest["files"]}
        self.no = {f["id"]: f["reason"] for f in manifest["facts"] if not f["value"]}
        self.off = [
            i for i in manifest["items"] if i["must_pass"] and i["status"] == "not_applicable"
        ]

    # Pieces

    def title(self, item: Row, *, must: bool = True) -> list[Row]:
        """``must``: say which are must-haves, where not all of them are."""
        named = [_n(item["title"] or item["id"])]
        return [*named, _t(" "), _MUST] if must and item["must_pass"] else named

    def by_id(self, item_id: str) -> list[Row]:
        item = self.items.get(item_id)
        return self.title(item) if item else [_n(item_id), _t(", which is not on this checklist")]

    def question(self, fact_id: str) -> list[Row]:
        words = self.terms.questions.get(fact_id)
        return [_n(words), _t(" ("), _n(fact_id), _t(")")] if words else [_n(fact_id)]

    def nos(self, item: Row) -> list[str]:
        """The questions whose No took an item off."""
        return [q for q in self.terms.applies_when.get(item["id"], ()) if q in self.no]

    def place(self, evidence: Row) -> list[Row]:
        source, file_id = evidence["source"], evidence.get("file_id")
        parts = [_t(_FROM[source]) if source in _FROM else _n(source)]
        if file_id:
            parts += [_t(": "), _p(self.files[file_id]) if file_id in self.files
                      else _t("a file that is not in this package")]
        if evidence.get("moments"):
            parts.append(_t(f", at {_times(evidence['moments'])}"))
        if origin := _origin(evidence):
            parts.append(_t(origin))
        return parts

    # Rows

    def answered(self) -> list[Row]:
        asked = self.manifest.get("questions_copied_by_partner") or []
        if not asked:
            return []
        silent = sum(q["answer"] is None for q in asked)
        return [_line([_t(
            f"{len(asked)}. The partner copied them in as questions from Databricks."
            + (f" Without an answer in words: {silent}." if silent else "")
        )])]

    def open(self) -> list[Row]:
        def those(*statuses: str) -> list[list[Row]]:
            return [
                self.title(i, must=False) + (
                    [_t(". It may not apply. Not answered: "),
                     *_joined(self.question(q) for q in i["unanswered"])] if i["unanswered"] else []
                )
                for i in self.manifest["items"] if i["must_pass"] and i["status"] in statuses
            ]

        found = [
            *_lines([_t("The app found nothing that shows:")], those("open", "unclear")),
            *_lines([_t("There is only the partner's word for:")], those("claimed")),
            *_lines([_t("There is something, but not every kind of proof that is asked for:")],
                    those("shown", "partly")),
            *_lines([_t("Something speaks against:")], those("conflict", "failed")),
            *_lines([_t("The app cannot check these, only Databricks can:")], those("databricks")),
        ]
        other = "Every other must-have" if found else "None. Every must-have"
        return [*found, _line([_t(
            f"{other} has each kind of proof that is asked for, as the app counts it, or was taken"
            " off by a No."
        )])]

    def about(self, item: Row) -> list[list[Row]]:
        """The evidence about an item, now and before, that says something about it."""
        now = [
            [*self.place(e), *([_t(", which speaks against it")]
                               if e["observation"] == "contradicts" else [])]
            for e in item["evidence"] if e["observation"] != "not_found"
        ]
        before = [
            [*self.source(e), _t(f", which spoke against it in check {e['check']}")]
            for e in self.manifest["earlier_contradictions"]
            if any(i["id"] == item["id"] for i in e["items"])
        ]
        return now + before

    def disputed(self) -> list[Row]:
        """A No with evidence about what it took off, whichever way that points."""
        return _lines([_t("There is evidence about:")], [
            [*self.title(i, must=False), _t(". No to: "), *_joined(
                [_n(self.terms.questions.get(q, q)), _t(" The partner's reason: "),
                 _short(self.no[q])]
                for q in self.nos(i)
            ), _t(". Evidence: "), *_joined(about)]
            for i in self.off if (about := self.about(i))
        ])

    def taken_off(self) -> list[Row]:
        """The others. An honest No is here, and nothing is said about it but what it did."""
        rest = [i for i in self.off if not self.about(i)]
        took = {q: [i for i in self.off if q in self.nos(i)] for q in self.no}
        reasons = list(dict.fromkeys(self.no[q] for i in rest for q in self.nos(i)))
        found = []
        if rest:
            why = [
                _t(" The partner's reasons: " if len(reasons) > 1 else " The partner's reason: "
                   if len(rest) == 1 else " The partner's reason for each: "),
                *_joined([_short(reason)] for reason in reasons), _t("."),
            ] if len(reasons) <= 3 else [_t(f" There are {len(reasons)} different reasons.")]
            found = [
                _line([_t(f"{len(rest)}, with nothing about {'it' if len(rest) == 1 else 'them'}"
                          " in the evidence."),
                       *(why if reasons else [])]),
                _line([*_joined(self.title(i, must=False) for i in rest), _t(".")]),
            ]
        nos = [
            [*self.question(q), _t(" No. The partner's reason: "), _p(self.no[q] or ""),
             _t(". It took off: "), *_joined(self.title(i, must=False) for i in took[q])]
            for q in took if took[q]
        ]
        return [*found, *([_line([], nos, "Each No with its reason")] if nos else [])] or [
            _line([_t("None.")])]

    def source(self, earlier: Row) -> list[Row]:
        source, name = earlier["source"], earlier["name"]
        return [
            _t(_FROM[source]) if source in _FROM else _n(source),
            *([_t(": "), _p(name)] if name is not None else []),
            *([_t(" (not in this package)")]
              if name is not None and earlier["file_id"] not in self.files else []),
            *([_t(", commit "), _n(earlier["commit_sha"])] if earlier["commit_sha"] else []),
        ]

    def again(self, earlier: Row) -> list[Row]:
        """What the same file is called in this package, and what it says now (#509)."""
        file_id = earlier["file_id"]
        name = self.files.get(file_id)
        if name is None:
            return []
        parts = [_t(" The same file is in this package")]
        if name != earlier["name"]:
            parts += [_t(" as "), _p(name)]
        kind = _KINDS.get(self.kinds[file_id], "File")
        # A clip is a demo, whatever it was uploaded as
        if kind != _FROM.get(earlier["source"]) and earlier["source"] != "demo":
            parts.append(_t(f", uploaded as {kind}"))
        answers = []
        for before in earlier["items"]:
            said = next((
                _NOW.get(e["observation"], "") for e in self.items.get(before["id"], {}).get(
                    "evidence", ())
                if e.get("file_id") == file_id  # also as another kind of file
            ), "it has no answer about ")
            answers.append([_t(said), *self.title(before, must=False)])
        return [*parts, _t(". Now "), *_joined(answers), _t(".")]

    def against(self) -> list[Row]:
        now = [
            [*self.title(i), *([_t(" (taken off by a No)")]
                               if i["status"] == "not_applicable" else []),
             _t(": "), *self.place(e)]
            for i in self.manifest["items"] for e in i["evidence"]
            if e["observation"] == "contradicts"
        ]
        found = [*_lines([_t("Now:")], now), *self.before("Before, and it no longer counts:")]
        return found or [_line([_t("Nothing, now or before.")])]

    def before(self, words: str) -> list[Row]:
        """What spoke against an item and no longer counts."""
        before = [
            [*self.source(e), _t(" spoke against "), *_joined(
                [*self.title(i), *([_t(f", at {_times(i['moments'])}")] if i["moments"] else [])]
                for i in e["items"]
            ), _t(f", in check {e['check']}. "), _n(e["why"]), *self.again(e)]
            for e in self.manifest["earlier_contradictions"]
        ]
        named = {
            (e["sha256"], i["id"])
            for e in self.manifest["earlier_contradictions"] for i in e["items"]
        }
        for f in self.manifest["withdrawn_files"]:
            left = [i for i in f["contradicted"] if (f["sha256"], i) not in named]
            if left:
                before.append([
                    _p(f["name"]), _t(", which the partner withdrew, spoke against "),
                    *_joined(self.by_id(i) for i in left),
                ])
        return _lines([_t(words)], before)

    def not_compared(self) -> list[Row]:
        found = []
        whys: dict[str, list[Row]] = {}
        for n in self.manifest["not_compared"]:
            whys.setdefault(n["why"], []).append(n)
        for why, rows in whys.items():
            found.append(_line([_n(why), _t(" "), *_joined(
                [*self.place(n), _t(f", with {len(n['item_ids'])}"
                                    f" item{'' if len(n['item_ids']) == 1 else 's'}")]
                for n in rows
            ), _t("."), *self.what_it_means(why, rows)]))
        if found:
            found.append(_line([], [
                [*self.place(n), _t(": "), *_joined(self.by_id(i) for i in n["item_ids"])]
                for n in self.manifest["not_compared"]
            ], "Which items. This could speak for or against them"))
        if self.no:
            found.append(_line([_t(
                "After a No, the app compares nothing with the items that it takes off."
            )]))
        return found or [_line([_t("None.")])]

    def what_it_means(self, why: str, rows: list[Row]) -> list[Row]:
        return []

    def on_paper(self) -> list[Row]:
        """Not for an item that asks for nothing else: there it is the right proof."""
        rows = []
        for item in sorted(self.manifest["items"], key=lambda i: not i["must_pass"]):
            shown = [e for e in item["evidence"] if e["observation"] == "supports"]
            if (
                item["status"] != "not_applicable" and shown
                and {e["source"] for e in shown} <= _PAPER
                and any(set(group) - _PAPER for group in self.terms.proof.get(item["id"], ()))
            ):
                rows.append([*self.title(item), _t(": "), *_joined(self.place(e) for e in shown)])
        return _lines(
            [_t("Nothing seen in a demo, in the logs or in the code shows these:")], rows
        ) or [_NONE]

    def left_out(self) -> list[Row]:
        """Where to look for what the partner did not confirm. There are good reasons for that."""
        return self.seen(self.manifest["left_out_points"],
                         "that the app's reader saw and the partner did not confirm")

    def seen(self, points: Sequence[Row], what: str) -> list[Row]:
        clips: dict[Any, list[float]] = {}
        for p in points:
            clips.setdefault(
                None if p.get("clip_withdrawn") else p["file_id"], []).append(p["start_s"])
        places = []
        for file_id, times in clips.items():
            more = f" and {len(times) - SHOWN} more" if len(times) > SHOWN else ""
            at = ", ".join(_clock(t) for t in times[:SHOWN] if t is not None)
            places.append([
                _t((f"at {at}{more} in " if at else "in ")
                   + ("" if file_id in self.files else "a clip that is not in this package")),
                *([_p(self.files[file_id])] if file_id in self.files else []),
            ])
        return [_line([
            _t(f"{len(points)} {what}, "),
            *_joined(places), _t(". Listed below."),
        ])] if points else []

    def not_real(self) -> list[Row]:
        """The partner's word about what the app found, not a finding that there is nothing."""
        said = self.manifest.get("partner_says_not_real") or []
        places = []
        for s in said:
            at = (
                f" at {_clock(s['start_s'])}" if s["start_s"] is not None
                else f" on or near page {s['page']}" if s["page"] is not None else ""
            )
            kinds = [_t(_LOOKS[k]) if k in _LOOKS else _n(k) for k in s["kinds"]]
            for n in range(len(kinds) - 1, 0, -1):
                kinds.insert(n, _t(" and "))
            places.append([
                _p(self.files[s["file_id"]]) if s["file_id"] in self.files
                else _t("a file that is not in this package"),
                _t(f"{at}, like "), *kinds,
            ])
        if not said:
            return []
        rest = places[SHOWN:]
        return [
            _line([_t(
                f"{len(said)}. The app saw {'this' if len(said) == 1 else 'these'} in the files."
                " The partner says that it is not a real one: "
            ), *_joined(places[:SHOWN]), _t(".")]),
            *([_line([], rest, f"and {len(rest)} more")] if rest else []),
        ]

    def draft(self) -> list[Row]:
        if not self.terms.is_draft:
            return []
        return [_line([
            _n(self.manifest["checklist"]["id"]), _t(" is a draft. Its items can still change."),
        ])]


class _DigestOf3(_Digest):
    not_said = "The partner said nothing about"

    def __init__(self, manifest: Row, terms: Terms) -> None:
        super().__init__(manifest, terms)
        self.claims = {c["item_id"]: c for c in manifest["claims"]}

    def place(self, evidence: Row) -> list[Row]:
        words = _reworded(evidence)
        return [*super().place(evidence), *([_t(words)] if words else [])]

    def what_it_means(self, why: str, rows: list[Row]) -> list[Row]:
        if why != LOGS_NOT_SEARCHED or all(n["source"] != "log" for n in rows):
            return []
        return [_t(
            " This means that the logs were not checked. The app cannot tell whether there never"
            " was a warehouse or it was stopped.")]

    def said(self, item: Row) -> list[Row]:
        if item["status"] == "not_applicable":
            nos = [[_n(self.terms.questions.get(q, q)), _t(" No, because "), _short(self.no[q])]
                   for q in self.nos(item)]
            return [_t(". The partner says: "), *(_joined(nos) or [_t("that it does not apply")])]
        claim = self.claims.get(item["id"])
        if claim is None:
            return [_t(f". {self.not_said} it")]
        first = f" (from check {claim['from_check']})" if "from_check" in claim else ""
        return [_t(". The partner says: "), _short(claim["words"]), *([_t(first)] if first else [])]

    def saw(self, item: Row) -> list[Row]:
        found = [[*self.place(e), _t(f", which {_SAYS.get(e['observation'], 'is about it')}")]
                 for e in item["evidence"] if e["observation"] != "not_found"]
        return [_t(". The app saw: "), *_joined(found)] if found else [
            _t(". The app saw nothing that shows it")]

    def to_go_through(self) -> list[Row]:
        """Every gap and every disagreement, with both sides (#567): what the partner says, and
        what the app saw and where. The people settle it when they meet."""
        kinds: dict[str, list[list[Row]]] = {k: [] for k in ("against", "word", "part", "nothing")}
        for item in sorted(self.manifest["items"], key=lambda i: not i["must_pass"]):
            status = item["status"]
            if any(e["observation"] == "contradicts" for e in item["evidence"]):
                kind = "against"
            elif status in ("shown", "partly"):
                kind = "part"
            elif status == "claimed":
                kind = "word"
            elif status in ("open", "unclear"):
                kind = "nothing"
            else:
                continue
            kinds[kind].append([
                *self.title(item), *([] if kind == "nothing" else [*self.said(item),
                                                                   *self.saw(item)]),
                *([_t(". It may not apply. Not answered: "),
                   *_joined(self.question(q) for q in item["unanswered"])]
                  if item["unanswered"] else []),
            ])
        no_and_demo = [[
            _n(self.terms.questions.get(f["id"], f["id"])), _t(" The partner says No, because "),
            _short(f["reason"]),
            # A reason of ours, and most of theirs, end with a period
            _t(f"{'' if str(f['reason']).endswith(('.', '!', '?')) else '.'}"
               " The demo seems to show it: "),
            *self.place({"source": "demo", "file_id": f["file_id"]}),
            _t(f", at {_clock(f['start_s'])}"),
        ] for f in self.manifest["facts"] if "start_s" in f]
        for_databricks = [self.title(i, must=False) for i in self.manifest["items"]
                          if i["must_pass"] and i["status"] == "databricks"]
        found = [
            *_lines([_t("Something speaks against:")], kinds["against"]),
            *_lines([_t("The partner says No, and the demo seems to show it:")], no_and_demo),
            *_lines([_t("There is only the partner's word for:")], kinds["word"]),
            *_lines([_t("There is something, but not every kind of proof that is asked for:")],
                    kinds["part"]),
            *_lines([_t(f"{self.not_said} these, and the app found nothing that shows them:")],
                    kinds["nothing"]),
            *_lines([_t("The app cannot check these, only Databricks can:")], for_databricks),
        ]
        return [*found, _line([_t(
            f"{'Every other item' if found else 'Nothing. Every item'} has each kind of proof that"
            " is asked for, as the app counts it, or was taken off by a No."
        )])]


class _DigestOf4(_DigestOf3):
    """The partner saw these in the list after the demo and left them open, so "said nothing" is
    not true (#568)."""

    not_said = "The partner has not said yes to"


class _DigestOf5(_DigestOf4):
    """The partner need not answer what the app saw in the demo (#567), so "did not confirm" would
    be true of two kinds."""

    def left_out(self) -> list[Row]:
        return [
            *self.seen(self.manifest.get("points_not_answered", ()),
                       "that the app saw and the partner did not say anything about"),
            *self.seen(self.manifest["left_out_points"],
                       "that the app saw and the partner left out or withdrew with the clip"),
        ]


def summary(manifest: Row, terms: Terms, layout: int) -> list[Row]:
    """What matters, for the first screen of the page and for the owner before they approve: rows
    with a ``title`` and ``lines``. The texts are plain, not HTML. ``kind`` "said" is what the
    partner wrote or named: it is shown in a box, so that it never reads as the app's words."""
    of_3 = (
        _DigestOf5 if layout >= FIRST_WITH_NOT_ANSWERED
        else _DigestOf4 if layout >= FIRST_WITH_NO_AND_DEMO else _DigestOf3)(manifest, terms)
    digest = _Digest(manifest, terms) if layout < 3 else of_3
    disputed, on_paper = digest.disputed(), digest.on_paper()
    if layout >= FIRST_WITH_NO_AND_DEMO and on_paper == [_NONE]:
        on_paper = []  # it made room for the No that the demo seems to speak against (#568)
    rows = [
        ("Questions answered", digest.answered()),
        *([("Open must-haves", digest.open())] if layout < 3 else []),
        ("Must-haves taken off by a No", disputed),
        ("What speaks against an item", digest.against()) if layout < 3 else (
            "What spoke against an item before", of_3.before("It no longer counts:")),
        ("Not compared by the app", digest.not_compared()),
        ("Only a document or a diagram from the partner", on_paper),
        ("Looks like a password or a token", digest.not_real()),
        ("Other demo points", digest.left_out()),
        ("The checklist", digest.draft()),
        # The longest, so it is last: all that is above it has to be on the first screen
        ("Other must-haves taken off by a No" if disputed else "Must-haves taken off by a No",
         digest.taken_off()),
    ]
    if layout >= 3:
        rows.insert(0, ("To go through with the partner", of_3.to_go_through()))
    return [{"title": title, "lines": lines} for title, lines in rows if lines]


def summary_of(manifest: Row, terms: Terms) -> list[Row] | None:
    """The summary that is on the manifest's own first page. None: that page has none, or cannot be
    made again, and then nobody can say what is on it."""
    if of(manifest, terms) is None or manifest["pages"]["layout"] == 1:
        return None
    return summary(manifest, terms, manifest["pages"]["layout"])


# --- The page to read first, with the summary on top ---------------------------------------------


def _parts(parts: Iterable[Row]) -> str:
    show = {"text": _text, "name": _name, "said": _marked,
            "strong": lambda text: f"<strong>{_text(text)}</strong>"}
    return "".join(show[part["kind"]](part["text"]) for part in parts)


def _fold(words: str, inner: str) -> str:
    """Closed on a screen, open on paper. It needs no script."""
    return f"<details><summary>{words}</summary>{inner}</details>"


def _summary(manifest: Row, terms: Terms, layout: int) -> str:
    def shown(line: Row) -> str:
        words = f"<p>{_parts(line['parts'])}</p>" if line["parts"] else ""
        under = _list(_parts(entry) for entry in line["under"]) if line["under"] else ""
        return words + (_fold(_text(line["fold"]), under) if line["fold"] else under)

    return (
        '<section class="short"><h2>In short</h2>'
        '<p class="note">Text in a <q>box</q> is the partner\'s, also the names of files.</p>'
    ) + "".join(
        f'<div class="row"><h3>{_text(row["title"])}</h3>'
        f"<div>{''.join(shown(line) for line in row['lines'])}</div></div>"
        for row in summary(manifest, terms, layout)
    ) + "</section>"


def _where(manifest: Row, names: _Names) -> str:
    rows = []
    for item in manifest["items"]:
        found = [e for e in item["evidence"] if e["observation"] != "not_found"]
        if found:
            off = item["status"] == "not_applicable"
            rows.append([
                names.of(item) + (_note("Taken off by a No") if off else "")
                + _assumed(item, names),
                "<br>".join(names.place(e) for e in found),
            ])
    return _section(
        "Where to look, item by item",
        _note(
            "Files and times that say something about an item, for it or against it. What the app"
            f" made of them is in {RESULTS_PAGE}."
        ),
        _table(["Item", "Evidence"], rows),
    )


def _other_answers(manifest: Row, terms: Terms, names: _Names) -> str:
    """Those that the summary does not have: the yes, and a No that took off no must-have."""
    digest = _Digest(manifest, terms)
    told = {q for item in digest.off for q in digest.nos(item)}
    rows = [
        [names.question(f["id"]), "Yes" if f["value"] else "No",
         _marked(f["reason"]) if f["reason"] else ""]
        for f in manifest["facts"] if f["id"] not in told
    ]
    return _fold(
        f"The partner's other answers ({len(rows)})",
        _note("A question without an answer counts as a yes.")
        + _table(["Question", "Answer", "Reason"], rows),
    ) if rows else ""


def _details(manifest: Row) -> str:
    checklist = manifest["checklist"] or {"id": "None", "sha256": ""}
    repeated = "First check" if manifest["origin"] == "first" else "Repeated check"
    prints = [
        *((_marked(f["name"]), f["sha256"]) for f in manifest["files"]),
        *((f"{_marked(f['name'])}<br>{_KINDS.get(f['kind'], 'File')}, {_size(f['size_bytes'])},"
           " withdrawn", f["sha256"]) for f in manifest["withdrawn_files"]),
    ]
    here = {sha256 for _, sha256 in prints}
    prints += dict.fromkeys(
        (_marked(e["name"]), e["sha256"]) for e in manifest["earlier_contradictions"]
        if e["sha256"] and e["sha256"] not in here
    )
    return _fold(
        "Fingerprints and technical details",
        _table(["What", "Value"], [
            ("Check", f"Number {_text(manifest['cycle_number'])}. {repeated}"),
            ("Checklist", f"{_name(checklist['id'])}<br>{_name(checklist['sha256'])}"),
            ("Commit", _name(manifest["commit_sha"] or "None")),
            ("Validation", _name(manifest["validation_id"])),
            ("Check id", _name(manifest["cycle_id"])),
            ("Package format", _name(manifest["format"])),
            ("App version", _name(manifest["app_version"])),
        ])
        + _table(["File", "Fingerprint (SHA-256)"], [
            [name, _name(sha256)] for name, sha256 in prints
        ])
        + _note(
            "manifest.json has all of this for programs, and also what is in"
            f" {RESULTS_PAGE}."
        ),
    )


def _short_evidence_page(
    manifest: Row, terms: Terms, layout: int, names_of: type[_Names] = _Names
) -> str:
    names = names_of(manifest, terms.questions, _marked)
    parts = {
        "Files": _section("Files", _table(["Name", "Kind", "Size", "Where in this package"], [
            [_marked(f["name"]), _KINDS.get(f["kind"], "File"), _size(f["size_bytes"]),
             _marked(f["entry"])]
            for f in manifest["files"]
        ])) if manifest["files"] else None,
        "Confirmed points of a demo": _points(manifest, names) if manifest["points"] else None,
        "Points that were left out": _left_out(manifest, names)
        if manifest["left_out_points"] else None,
        # Only from layout 5 on, and only when there are any
        **({"Points not answered": _not_answered(manifest, names)}
           if manifest.get("points_not_answered") else {}),
        "Evidence for an item": _where(manifest, names)
        if any(e["observation"] != "not_found" for i in manifest["items"] for e in i["evidence"])
        else None,
        "Claims": _claims(manifest, names) if manifest["claims"] else None,
    }
    none = [title for title, part in parts.items() if part is None]
    whose = _table(
        ["Product, as the partner calls it", "Company, as the partner calls it", "Type"],
        [[_marked(manifest["product_name"]), _marked(manifest["partner_name"]),
          _name(_TRACKS.get(manifest["track"], manifest["track"] or "No type"))]],
    )
    return _frame(
        "Evidence for a review by Databricks", whose, _STYLE_2,
        '<p class="note"><strong>Read this page and open the files first.</strong> The app\'s own'
        f" statuses and score are in {RESULTS_PAGE}, for after that. The app PartyFact put this"
        " together. It is no verdict: only a Databricks partner engineer decides.</p>",
        _nothing_new(manifest),
        _summary(manifest, terms, layout),
        _questions(manifest),
        _section("Description", _words(manifest["expectations"] or "", PARTNER)),
        *(part for part in parts.values() if part is not None),
        f"<p>There are none of these: {'; '.join(none).lower()}.</p>" if none else "",
        _section(
            "About this package", _other_answers(manifest, terms, names), _details(manifest)
        ),
    )


# With a border, because paper has no background
_MARK: Final = """q{quotes:none;padding:0 .25em;border:1px solid #8b949e;border-radius:3px;
background:#f3f5f7;color:#1b1f23;-webkit-box-decoration-break:clone;box-decoration-break:clone}
"""
_STYLE_2: Final = _MARK + """
:root{color-scheme:light}
body{margin:0 auto;max-width:64rem;padding:1rem 1.25rem 2rem;color:#1b1f23;background:#fff;
font:.9375rem/1.45 system-ui,sans-serif;overflow-wrap:anywhere}
h1{font-size:1.375rem;line-height:1.2;margin:0}
h2{font-size:1.125rem;margin:1.5rem 0 .25rem;padding-top:.5rem;border-top:1px solid #c9ced4}
h3{font-size:.875rem;margin:0}
p{margin:.2rem 0}
ul{margin:.1rem 0;padding-left:1.1rem}
li{margin:.15rem 0}
.note,footer{color:#4a5159;font-size:.875rem}
.short{border:2px solid #1b1f23;padding:.25rem .9rem;margin:.5rem 0;font-size:.875rem;
line-height:1.4}
.short h2{display:inline-block;margin:0 .75rem 0 0;padding:.15rem 0 .25rem;border:0}
.short>.note{display:inline-block}
.row{display:grid;grid-template-columns:11rem minmax(0,1fr);gap:0 1rem;padding:.25rem 0;
border-top:1px solid #dde1e5}
.row p{margin:0}
summary{cursor:pointer;color:#4a5159;width:fit-content}
blockquote{margin:.3rem 0;padding:.3rem .75rem;background:#f3f5f7;border:1px solid #c9ced4;
overflow:hidden}
blockquote p{white-space:pre-wrap}
table{width:100%;table-layout:fixed;border-collapse:collapse;margin:.25rem 0}
th,td{text-align:left;vertical-align:top;padding:.2rem .75rem .2rem 0;
border-bottom:1px solid #dde1e5}
header th{font-weight:400;font-size:.8125rem;color:#4a5159;border:0;padding-bottom:0}
@media screen and (max-width:40rem){thead{display:none}tr,td,.row{display:block}
tr{padding:.4rem 0;border-bottom:1px solid #dde1e5}td{padding:.15rem 0;border:0}
td::before{content:attr(data-of);display:block;color:#4a5159;font-size:.875rem}}
@media print{body{max-width:none;padding:0;font-size:10pt}
details::details-content{content-visibility:visible;block-size:auto;display:block}
h2,h3,summary{break-after:avoid}li,tr,blockquote{break-inside:avoid}
thead{display:table-header-group}}
"""


def _layout_1(manifest: Row, terms: Terms) -> dict[str, str]:
    return {
        EVIDENCE_PAGE: _evidence_page(manifest, terms.questions),
        RESULTS_PAGE: _results_page(manifest, terms.questions),
    }


def _layout_2(manifest: Row, terms: Terms) -> dict[str, str]:
    return {
        EVIDENCE_PAGE: _short_evidence_page(manifest, terms, 2),
        RESULTS_PAGE: _results_page(manifest, terms.questions, _marked, _STYLE + _MARK),
    }


def _layout_3(manifest: Row, terms: Terms, layout: int = 3) -> dict[str, str]:
    """The second, with every gap and disagreement first, and the score in two parts (#567). An
    answer that was found with another description says so (#514)."""
    return {
        EVIDENCE_PAGE: _short_evidence_page(manifest, terms, layout, _NamesOf3),
        RESULTS_PAGE: _results_page(
            manifest, terms.questions, _marked, _STYLE + _MARK, _NamesOf3,
            _score(manifest, terms)),
    }


def _layout_4(manifest: Row, terms: Terms) -> dict[str, str]:
    """The third, with each No that the demo seems to speak against (#568), and without the row
    about documents when it only says "None". Only a manifest for this layout names such a No
    (``facts``), so the third is what it was."""
    return _layout_3(manifest, terms, 4)


def _layout_5(manifest: Row, terms: Terms) -> dict[str, str]:
    """The fourth, with what the app saw in the demo and the partner did not answer (#567). Only a
    manifest for this layout has it (``points_not_answered``)."""
    return _layout_3(manifest, terms, 5)


LAYOUTS: Final[dict[int, Callable[[Row, Terms], dict[str, str]]]] = {
    1: _layout_1,  # its first page has no summary; only for what was approved with it
    2: _layout_2,  # the same: both were deployed, so neither is ever changed
    3: _layout_3,
    4: _layout_4,
    5: _layout_5,
}
# The first with the partner's word in the score, so its manifest has the whole of it
FIRST_WITH_WORD: Final = 3
# The first with a No that the demo seems to speak against, so only from here on ``facts`` says it
FIRST_WITH_NO_AND_DEMO: Final = 4
# The first with the points that the partner did not answer, so only from here on it has them
FIRST_WITH_NOT_ANSWERED: Final = 5
LAYOUT: Final = max(LAYOUTS)


def render(manifest: Row, terms: Terms, layout: int = LAYOUT) -> dict[str, str]:
    """Each page of the package by its name in the zip. Its ``pages`` field is not looked at."""
    return LAYOUTS[layout](manifest, terms)


def _hashes(pages: dict[str, str]) -> list[Row]:
    return [
        {"entry": entry, "sha256": hashlib.sha256(page.encode()).hexdigest()}
        for entry, page in pages.items()
    ]


def listed(manifest: Row, terms: Terms, layout: int | None = None) -> Row:
    """What the manifest says about its pages. ``layout``: the approved one, if the app has it."""
    used = layout if layout in LAYOUTS else LAYOUT
    assert used is not None
    return {"layout": used, "files": _hashes(render(manifest, terms, used))}


def of(manifest: Row, terms: Terms) -> dict[str, str] | None:
    """The very pages that a manifest names, each compared with its hash. None: it is from before
    there were any, or this version of the app cannot make them again."""
    said = manifest.get("pages")
    if said is None or said["layout"] not in LAYOUTS:
        return None
    pages = render(manifest, terms, said["layout"])
    return pages if _hashes(pages) == said["files"] else None
