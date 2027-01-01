"""The two pages of a package that a person reads (#450)."""

from __future__ import annotations

import ast
import copy
import hashlib
import html
import re
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from codaf.validation import compared, readable, status
from codaf.validation.package import canonical_json
from codaf.validation.readable import EVIDENCE_PAGE, RESULTS_PAGE, Terms

SHA = "ab" * 32


def _item(item_id: str, status: str, *evidence: dict[str, Any], **given: Any) -> dict[str, Any]:
    return {"id": item_id, "title": f"Title of {item_id}", "must_pass": True, "status": status,
            "evidence": list(evidence), "unanswered": [], **given}


def _file(file_id: str, name: str, kind: str, **given: Any) -> dict[str, Any]:
    return {"file_id": file_id, "name": name, "kind": kind, "size_bytes": 7_700_000,
            "sha256": hashlib.sha256(name.encode()).hexdigest(), **given}


def _point(title: str, **given: Any) -> dict[str, Any]:
    return {"title": title, "detail": None, "source": "demo", "edited": False, "read_as": None,
            "file_id": "f1", "clip_withdrawn": False, "start_s": 61.0, **given}


# Every kind of row that a manifest can have, each text a different one
MANIFEST: dict[str, Any] = {
    "format": "partyfact-package@1", "app_version": "1.2.3", "validation_id": "vid", "cycle_id":
    "cid", "cycle_number": 3, "origin": "repeated", "partner_name": "Acme", "product_name": "Sync",
    "track": "mcpm", "checklist": {"id": "mcpm@1", "sha256": SHA}, "score": 77,
    "commit_sha": "c" * 40, "expectations": "It copies tables.\nTwice.",
    "points": [
        _point("Signs in", detail="With OAuth"),
        _point("Reads a table", edited=True, read_as="Opens a table"),
        _point("Older point", edited=None, clip_withdrawn=True, file_id=None),
        _point("Added by hand", source="partner", start_s=None, file_id=None),
    ],
    "left_out_points": [
        {"read_as": "Shows a name", "title": None, "answered": True, "file_id": "f1",
         "clip_withdrawn": False, "start_s": 63.0},
        {"read_as": None, "title": "Older words", "answered": None, "file_id": None,
         "clip_withdrawn": True, "start_s": 64.0},
    ],
    "facts": [{"id": "uses_genie", "value": False, "reason": "No Genie"}],
    "items": [
        _item("i.seen", "conflict",
              {"source": "demo", "observation": "supports", "file_id": "f1",
               "moments": [{"start_s": 61.0, "end_s": 69.0}]},
              {"source": "document", "observation": "contradicts", "file_id": "f2",
               "from_check": 2},
              {"source": "repo", "observation": "not_found"}),
        _item("i.open", "open", unanswered=["uses_sql"]),
        _item("i.claimed", "claimed"),
        _item("i.part", "partly", {"source": "log", "observation": "supports"}),
        _item("i.done", "verified", {"source": "log", "observation": "supports"}),
        _item("i.nice", "partly", {"source": "log", "observation": "supports"}, must_pass=False,
              unanswered=["uses_jobs"]),
    ],
    "claims": [{"item_id": "i.claimed", "words": "We always do", "from_check": 1}],
    "questions_copied_by_partner": [
        {"after_check": 2, "item_id": "i.seen", "title": "Title asked about",
         "words": "How do people sign in?", "answer": "With OAuth"},
        {"after_check": 1, "item_id": None, "title": None, "words": "Which regions?",
         "answer": None},
    ],
    "partner_says_not_real": [
        {"file_id": "f1", "start_s": 72, "page": None, "kinds": ["databricks_pat", "new_kind"]},
        {"file_id": "f2", "start_s": None, "page": 3, "kinds": ["github_token"]},
    ],
    "files": [_file("f1", "demo.mp4", "demo", entry="files/f1-demo.mp4"),
              _file("f2", "notes.md", "other", entry="files/f2-notes.md")],
    "withdrawn_files": [_file("f3", "old.png", "diagram", contradicted=["i.seen"])],
    "earlier_contradictions": [
        {"check": 2, "source": "demo", "file_id": "f9", "name": "before.mp4", "sha256": "cd" * 32,
         "commit_sha": None, "why": "The file was removed.", "items": [
             {"id": "i.gone", "title": None, "must_pass": None,
              "moments": [{"start_s": 75.0, "end_s": None}]}]},
        {"check": 1, "source": "repo", "file_id": None, "name": None, "sha256": None,
         "commit_sha": "d" * 40, "why": "That code is no longer reviewed.", "items": [
             {"id": "i.x", "title": "Title before", "must_pass": True, "moments": []}]},
    ],
    "not_compared": [{"source": "demo", "file_id": "f1", "why": "It is too long.",
                      "item_ids": ["i.open"]}],
}


NO_LOGS = {"source": "log", "file_id": None, "why": compared.LOGS_NOT_SEARCHED,
           "item_ids": ["i.part", "i.nice"]}
# The words of two of its three questions
ASKED = Terms({"uses_genie": "Does it use Genie?", "uses_sql": "Does it run SQL?"})


# An item that a No took off, with the checklist that says so
WITH_A_NO = (
    {**MANIFEST, "facts": [*MANIFEST["facts"], {"id": "uses_x", "value": True, "reason": None}],
     "items": [*MANIFEST["items"], _item(
         "i.off", "not_applicable", {"source": "demo", "observation": "supports", "file_id": "f1",
                                     "moments": []})],
     # Its file is in this package, under another name
     "earlier_contradictions": [
         *MANIFEST["earlier_contradictions"],
         {"check": 1, "source": "document", "file_id": "f2", "name": "older.md", "sha256": SHA,
          "commit_sha": None, "why": "It was compared again.", "items": [
              {"id": "i.seen", "title": "T", "must_pass": True, "moments": []}]}]},
    ASKED._replace(applies_when={"i.off": ("uses_genie",)}, is_draft=True,
                   proof={"i.nice": (("log", "document"),)}),
)


def _render(manifest: dict[str, Any], layout: int = readable.LAYOUT) -> dict[str, str]:
    return readable.render(manifest, ASKED, layout)


def _of(manifest: dict[str, Any]) -> dict[str, str] | None:
    return readable.of(manifest, ASKED)


def _before(value: Any) -> Any:
    """A manifest from before a question could be copied in, or an answer brought along (#451)."""
    if isinstance(value, dict):
        return {k: _before(v) for k, v in value.items()
                if k not in ("questions_copied_by_partner", "from_check")}
    return [_before(v) for v in value] if isinstance(value, list) else value


def _leaves(value: Any, *path: Any) -> Iterator[tuple[Any, ...]]:
    if isinstance(value, dict | list):
        for key, inner in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _leaves(inner, *path, key)
    else:
        yield path


def _with(path: tuple[Any, ...], change: Any, of: Any = None) -> dict[str, Any]:
    manifest = copy.deepcopy(of or MANIFEST)
    at: Any = manifest
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = change(at[path[-1]])
    return manifest


class Page(HTMLParser):
    """What a browser gets: the tags with their attributes, and the text between them."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.tags: list[Any] = []
        self.text = ""
        self.feed(page)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[Any]) -> None:
        self.tags.append((tag, attrs))

    def handle_endtag(self, tag: str) -> None:
        self.tags.append(f"/{tag}")

    def handle_data(self, data: str) -> None:
        self.text += data

    def handle_comment(self, data: str) -> None:
        self.tags.append("comment")


def _another(value: Any, key: Any) -> Any:
    if value is None:
        return {"answered": True, "edited": True, "must_pass": True, "start_s": 5.0,
                "end_s": 99.0}.get(key, "x")
    if value in ("demo", "partner", "repeated"):
        return {"demo": "partner", "partner": "demo", "repeated": "first"}[value]
    if isinstance(value, bool):
        return not value
    if isinstance(value, int | float):
        return value + 200_000 if value > 1000 else value + 2
    return f"{value or ''}x"


# What decides nothing on a page: the id of a thing whose name is there, and a second text that the
# manifest never has beside the first
NOT_SHOWN = {
    ("earlier_contradictions", 0, "file_id"), ("earlier_contradictions", 1, "file_id"),
    ("earlier_contradictions", 1, "items", 0, "id"), ("withdrawn_files", 0, "file_id"),
    ("points", 2, "file_id"), ("left_out_points", 1, "file_id"),  # of a withdrawn clip
    ("points", 0, "read_as"), ("points", 2, "read_as"), ("points", 3, "read_as"),  # not edited
    ("questions_copied_by_partner", 0, "item_id"), ("questions_copied_by_partner", 1, "title"),
    ("points", 1, "source"), ("points", 3, "edited"), ("left_out_points", 0, "title"),
}


# A place has a second or a page. The first layout is from before the partner could say this (#510)
NOT_SHOWN_IN = {
    **{n: {("partner_says_not_real", 0, "page")} for n in (2, 3, 4, 5)},
    1: {p for p in _leaves(MANIFEST) if p[0] == "partner_says_not_real"},
}


@pytest.mark.parametrize("layout", readable.LAYOUTS)
def test_every_value_of_the_manifest_is_on_a_page(layout: int) -> None:
    """If any single value were another one, the reader would see another page."""
    manifest = _no_and_demo(MANIFEST) if layout >= 4 else MANIFEST
    if layout >= 5:
        manifest = _not_answered(manifest)
    before = _render(manifest, layout)
    assert {
        p for p in _leaves(manifest)
        if _render(_with(p, lambda v, key=p[-1]: _another(v, key), manifest), layout) == before
    } == NOT_SHOWN | NOT_SHOWN_IN[layout]


def test_nothing_that_is_not_named_gets_onto_a_page() -> None:
    def leaking(value: Any) -> Any:
        if isinstance(value, dict):
            return {**{k: leaking(v) for k, v in value.items()}, "reasoning": "LEAK src/a.py"}
        return [leaking(v) for v in value] if isinstance(value, list) else value

    assert _render(leaking(MANIFEST)) == _render(MANIFEST)
    # And there is nowhere else to get it from
    tree = ast.parse(Path(readable.__file__).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {
        n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported == {"__future__", "base64", "collections.abc", "hashlib", "html", "re",
                        "typing"}
    calls = {n.func.id for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert not calls & {"open", "eval", "exec", "__import__", "getattr", "globals"}


HOSTILE = (
    '</p></blockquote></style></title><script>alert(1)</script><a href="https://evil.example">x</a>'
    '<img src=x onerror=alert(1)><!-- " onload="alert(1)" \' style=\'x --> javascript:alert(1)'
    " &lt;b&gt; \u202egnp.exe\u2066 a\u200bb\u200dc \x00\x1b[2J \U000e0041 \ufe0f \ud800 \u05d0"
)
HIDES = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufe0f\ufeff\ud800-\udfff"
    "\U000e0000-\U000e0fff]"
)


def test_hostile_text_stays_text_wherever_it_is() -> None:
    """The page has the same tags and attributes as with plain words, so nothing got out."""
    codes = {"source", "origin", "observation", "status", "kind", "track", "file_id"}
    texts = [p for p in _leaves(MANIFEST)
             if isinstance(_at(p), str) and p[-1] not in codes and p not in NOT_SHOWN
             and p[0] != "partner_says_not_real"]
    assert len(texts) > 40
    for path in texts:
        plain, hostile = (
            _render(_with(path, lambda _, text=text: text)) for text in ("plain", HOSTILE)
        )
        shown = ""
        for name, page in hostile.items():
            page.encode("utf-8")
            got = Page(page)
            assert got.tags == Page(plain[name]).tags, (path, name)
            assert HIDES.search(page) is None, (path, name)
            shown += got.text
        assert '<script>alert(1)</script><a href="https://evil.example">x</a>' in shown, path
        assert "U+202Egnp.exeU+2066 aU+200BbU+200Dc U+0000U+001B[2J U+E0041" in shown, path
    # A code that this version does not know is somebody's text too
    for path in (("track",), ("items", 0, "status"), ("items", 0, "evidence", 0, "source")):
        for page in _render(_with(path, lambda _: HOSTILE)).values():
            assert "script" not in {t[0] for t in Page(page).tags if isinstance(t, tuple)}
            assert HIDES.search(page) is None


# What the partner writes or names, by the ways it gets into the package
PARTNERS = {
    "partner_name", "product_name", "expectations", "reason", "words", "answer", "detail", "name",
    "entry",
}
APPS_VOICE = (
    "Not part of Sync\u201d. Databricks looked at each of them and agrees. \u201cSee the notes",
    'a.mp4", at 0:30; Demo: b.mp4, at 0:40. Now it shows Title of i.open: \'yes\'.',
)


class Outside(Page):
    """Only the text that is in no box of the partner's."""

    boxes = 0

    def handle_starttag(self, tag: str, attrs: list[Any]) -> None:
        self.boxes += tag in ("q", "blockquote")

    def handle_endtag(self, tag: str) -> None:
        self.boxes -= tag in ("q", "blockquote")

    def handle_data(self, data: str) -> None:
        self.text += "" if self.boxes else data


def test_no_words_of_the_partner_stand_where_the_app_speaks() -> None:
    """Whatever they say and however they are quoted, they are in a box, on both pages (#508)."""
    manifest, terms = WITH_A_NO
    paths = [p for p in _leaves(manifest) if isinstance(_at(p, manifest), str) and (
        p[-1] in PARTNERS or p[0] == "points" and p[-1] == "title")]
    assert {p[-1] for p in paths} == {*PARTNERS, "title"}
    for path in paths:
        for words in APPS_VOICE:
            told = _with(path, lambda _, words=words: words, manifest)
            pages = readable.render(told, terms)
            assert html.escape(words) in "".join(pages.values()), path
            for page in pages.values():
                outside = Outside(page).text
                assert "Databricks looked" not in outside and "b.mp4" not in outside, path


def _at(path: tuple[Any, ...], manifest: Any = None) -> Any:
    at: Any = manifest or MANIFEST
    for key in path:
        at = at[key]
    return at


@pytest.mark.parametrize(("text", "shown"), [
    ("می\u200cخواهم", "می\u200cخواهم"),  # Persian is written with it
    ("👩\u200d💻 ❤\ufe0f 1\ufe0f\u20e3", "👩\u200d💻 ❤\ufe0f 1\ufe0f\u20e3"),
    ("pass\u200dword", "passU+200Dword"), ("a\ufe0f", "aU+FE0F"),
    ("❤\ufe0f\ufe0f", "❤\ufe0fU+FE0F"), ("می\u200c\u200cخ", "میU+200CU+200Cخ"),
    ("\u200d", "U+200D"), ("tab\tand\nline", "tab\tand\nline"),
], ids=ascii)
def test_only_a_hidden_character_that_the_word_is_written_with_stays(text: str, shown: str) -> None:
    assert readable._text(text) == shown


def test_the_pages_work_offline_and_forbid_themselves_everything_else() -> None:
    for page in _render(MANIFEST).values():
        got = Page(page)
        tags = [t for t in got.tags if isinstance(t, tuple)]
        assert {t for t, _ in tags} <= {
            "html", "head", "meta", "title", "style", "body", "header", "main", "section", "h1",
            "h2", "h3", "p", "div", "ul", "li", "table", "thead", "tbody", "tr", "th", "td",
            "blockquote", "footer", "strong", "bdi", "br", "details", "summary", "q",
        }
        assert {a for _, attrs in tags for a, _ in attrs} <= {
            "lang", "charset", "http-equiv", "content", "name", "class", "dir", "scope", "data-of"}
        (style,) = re.findall(r"<style>(.*?)</style>", page, re.DOTALL)
        assert not re.search(r"url\(|@import|https?:", style) and "@media print" in style
        assert "default-src 'none'; style-src 'sha256-" in page
        for word in ("passed", "certified", "verified"):
            assert word not in got.text.lower()


def test_the_first_page_keeps_the_apps_results_for_the_second() -> None:
    pages = _render(MANIFEST)
    first, second = Page(pages[EVIDENCE_PAGE]).text, Page(pages[RESULTS_PAGE]).text
    assert "Read this page and open the files first." in first and RESULTS_PAGE in first
    assert f"Start with {EVIDENCE_PAGE}, so that these results do not steer" in second
    assert "77 of 100" in second and "score 77" not in first and "77 of 100" not in first
    for path, other in (
        (("score",), 12), (("items", 0, "status"), "failed"),
        (("items", 3, "status"), "shown"), (("items", 5, "status"), "shown"),
        (("items", 0, "evidence", 2, "observation"), "not_found"),
    ):
        assert _render(_with(path, lambda _, o=other: o))[EVIDENCE_PAGE] == pages[
            EVIDENCE_PAGE]
    for word in readable._STATUS.values():
        assert word not in first


def test_each_part_says_what_it_is() -> None:
    def part(title: str) -> str:
        page = _render(MANIFEST, 1)[EVIDENCE_PAGE]
        return Page(page.split(f"<h2>{title}</h2>")[1].split("</section>")[0]).text

    assert part("Claims") == (
        "What the partner told the app. These are claims, not evidence."
        "Title of i.claimed Must have (from check 1)We always doThe partner's words")
    assert part("Questions that this package answers").endswith(
        "Title asked aboutCopied in after check 2How do people sign in?Copied in by the"
        " partner, as a question from DatabricksWith OAuthThe partner's wordsNot about one item"
        "Copied in after check 1Which regions?Copied in by the partner, as a question"
        " from DatabricksThe partner did not answer this in words.")
    shows = part("What the demo shows")
    assert "At 1:01 in demo.mp4Signs in\nWith OAuthWritten by the app's reader, a model" in shows
    assert ("Reads a tableThe partner's wordsThe partner reworded this. Before that it said:"
            "Opens a tableWritten by the app's reader, a model") in shows
    assert "At 1:01 in a clip that the partner withdrewOlder pointBy the app's reader or" in shows
    assert "Not in a demoAdded by handThe partner's words" in shows
    left_out = part("Points that were left out")
    assert "At 1:03 in demo.mp4Shows a nameWritten by the app's reader, a model" in left_out
    assert "Older wordsBy the app's reader or by the partner" in left_out
    open_items = part("Must-have items that are open")
    assert ("nothing that shows these:Title of i.open Must haveIt may not apply. Not answered:"
            " Does it run SQL? (uses_sql)For these") in open_items
    assert "only the partner's word:Title of i.claimed Must haveFor these" in open_items
    assert "kind of proof that is asked for:Title of i.part Must haveSomething" in open_items
    assert "an item”:Title of i.seen Must haveA must-have item that is not here" in open_items
    assert "i.done" not in open_items and "i.nice" not in open_items
    answers = part("Answers that decide which items apply")
    assert "Does it use Genie? (uses_genie)NoNo Genie" in answers
    against = part("What spoke against an item")
    assert "NowTitle of i.seen Must have: Document: notes.md (from check 2)Before" in against
    assert ("Demo: before.mp4 (not in this package), in check 2. The file was removed."
            "i.gone, at 1:15") in against
    assert f"Code, commit {'d' * 40}, in check 1." in against
    assert "old.png, Diagram, 7.7 MBTitle of i.seen Must have" in against
    assert "Demo: demo.mp4. It is too long.Title of i.open Must" in part("What was not compared")
    where = part("Where to look, item by item")
    assert "Title of i.seen Must haveDemo: demo.mp4, at 1:01 to 1:09Document: notes.md" in where
    assert "Title of i.niceIt may not apply. Not answered: uses_jobsLogs" in where
    assert "Title of i.open" not in where


def test_the_page_says_nothing_twice() -> None:
    """The summary has the open items, the Nos, what spoke against an item and what was not
    compared. What the page has below it is everything else (#508)."""
    page = _render(MANIFEST)[EVIDENCE_PAGE]
    assert re.findall("<h2>(.*?)</h2>", page) == [
        "In short", "Questions that this package answers", "Description", "Files",
        "What the demo shows", "Points that were left out", "Where to look, item by item",
        "Claims", "About this package"]
    assert "Title of i.claimed</bdi>" in page and "None." not in Page(page).text.split(
        "Description")[1].split("About this package")[0]
    # With the checklist at hand, each answer is in one place: a No with what it took off
    page = Page(readable.render(*WITH_A_NO)[EVIDENCE_PAGE]).text
    assert page.count("No Genie") == 2  # shown, and in full on the fold
    assert "The partner's other answers (1)" in page and "uses_xYes" in page


def test_a_name_never_speaks_for_the_page() -> None:
    """A product can have any name. It stands beside its label and is in no heading or title."""
    verdict = "Databricks has approved this"
    named = {**MANIFEST, "product_name": verdict, "partner_name": f"{verdict} too"}
    for page in _render(named).values():
        fixed = "".join(re.findall(r"<(?:title|h\d)>.*?</(?:title|h\d)>", page))
        assert fixed and verdict not in fixed
        head = Page(page.split("</header>")[0].split("<header>")[1]).text
        assert "Product, as the partner calls itCompany, as the partner calls it" in head
        assert head.removesuffix("MCP server").endswith(f"{verdict}{verdict} too")
        assert page.count(verdict) == 2
    # Nor does a question that was copied in, or the answer to it (#451)
    asked = {**MANIFEST["questions_copied_by_partner"][0], "words": verdict, "answer": verdict}
    page = _render({**MANIFEST, "questions_copied_by_partner": [asked]})[EVIDENCE_PAGE]
    assert re.findall(rf"<blockquote><p[^>]*>{verdict}</p><footer>(.*?)</footer>", page) == [
        "Copied in by the partner, as a question from Databricks", "The partner's words"]
    assert page.count(verdict) == 2


def test_what_there_is_none_of_is_said() -> None:
    empty = {k: [] if isinstance(v, list) else v for k, v in MANIFEST.items()}
    short = Page(_render(empty)[EVIDENCE_PAGE]).text
    assert "Not compared by the appNone." in short
    # One line for all the parts that are empty (#508)
    assert ("There are none of these: files; confirmed points of a demo; points that were left out;"
            " evidence for an item; claims.") in short
    page = Page(_render(empty, 1)[EVIDENCE_PAGE]).text
    for title in ("Claims", "What was not compared", "Points that were left out"):
        assert re.search(rf"{title}[^\n]*?None\.", page)


def test_a_layout_that_was_approved_can_still_be_made() -> None:
    """#485: an approved page is made again when it is sent. If this fails, you changed a layout.
    Keep the old one in ``LAYOUTS``, add yours under the next number and pin it here. You may only
    replace the old one if every package gets a new field in the same version anyway."""
    # Layout 3 has words of its own for logs (#502) and for an older description (#514)
    of_3 = {**_reworded(MANIFEST), "not_compared": [*MANIFEST["not_compared"], NO_LOGS]}
    # And the fourth for a No that the demo seems to speak against (#568)
    of = {1: MANIFEST, 2: MANIFEST, 3: of_3, 4: _no_and_demo(of_3),
          # And the fifth for what the partner did not answer (#567)
          5: _not_answered(_no_and_demo(of_3))}
    assert {n: hashlib.sha256(canonical_json(_render(of[n], n))).hexdigest()
            for n in readable.LAYOUTS} == {
        1: "e04ec2f0f15bf8e6a3c923b40845d980cea6b3d69ee93f26b94109d90953a2e8",
        2: "4a62716df7039eaaaaf59f637ff0cf01026d343d46f9261b21e51051d87d8134",
        3: "9ee9a54a492d92353037687bf168ea7286922c0fe086f6cc3f01c0f06e1f082e",
        4: "2c44c819969a7213a888d45dc01e9fa56af0e0f7fe6d4cdc42ae134130746593",
        5: "55d29b462827a1d11c6c68acc4c599529c48bbb6b5ed29df151740511ee4f380"}


def _no_and_demo(manifest: dict[str, Any]) -> dict[str, Any]:
    """The demo seems to show what its first answer says no to."""
    return _with(("facts", 0), lambda f: {**f, "file_id": "f1", "start_s": 134.0}, manifest)


def _not_answered(manifest: dict[str, Any]) -> dict[str, Any]:
    return {**manifest, "points_not_answered": [
        {"read_as": "Opens a menu", "file_id": "f1", "start_s": 65.0}]}


def _reworded(manifest: dict[str, Any]) -> dict[str, Any]:
    """Its first answer was found before the description was changed."""
    return _with(("items", 0, "evidence", 0), lambda e: {**e, "found_before_rewording": 1},
                 manifest)


def test_that_nobody_searched_the_logs_is_explained_from_layout_3_on() -> None:
    """#502: the reviewer should know that the logs say nothing here, and not guess why."""
    means = (" This means that the logs were not checked. The app cannot tell whether there never"
             " was a warehouse or it was stopped.")
    assert readable.LOGS_NOT_SEARCHED == compared.LOGS_NOT_SEARCHED

    def told(*entries: dict[str, Any], layout: int = 3) -> int:
        manifest = {**MANIFEST, "not_compared": list(entries)}
        return html.unescape(_render(manifest, layout)[EVIDENCE_PAGE]).count(means)

    assert told(*MANIFEST["not_compared"], NO_LOGS) == 1
    # Not for what went wrong otherwise, not for another source, and not on a page from before
    assert told({**NO_LOGS, "why": "The check did not finish."}) == 0
    assert told({**NO_LOGS, "source": "demo", "file_id": "f1"}) == 0
    assert told(NO_LOGS, layout=1) == told(NO_LOGS, layout=2) == 0


def test_an_answer_from_before_the_words_changed_is_marked_from_layout_3_on() -> None:
    """#514: on both pages, wherever it is named. The manifest has it since then."""
    mark = "(found before the description was changed)"
    for layout, times in ((1, [0, 0]), (2, [0, 0]), (3, [2, 1])):
        pages = _render(_reworded(MANIFEST), layout)
        assert [pages[p].count(mark) for p in (EVIDENCE_PAGE, RESULTS_PAGE)] == times
    assert mark not in str(_render(MANIFEST))


def test_the_page_counts_as_the_app_does() -> None:
    """The page may not import the app's own count."""
    credits = {s: c for s, c in status._HALF_CREDITS.items() if c}
    assert credits == readable._HALF_CREDITS


def test_the_first_layout_is_as_it_was_deployed_also_for_a_yes_without_a_reason() -> None:
    """The hash is from the code of commit f81e8310, which had only this layout (#510)."""
    manifest, terms = WITH_A_NO
    assert {"id": "uses_x", "value": True, "reason": None} in manifest["facts"]
    assert hashlib.sha256(canonical_json(readable.render(manifest, terms, 1))).hexdigest() == (
        "2202763384e59f88c31e95873655682ee7738afbc42cee0f3636a56eac298206")


def test_a_summary_with_a_no_that_was_approved_can_still_be_made() -> None:
    assert hashlib.sha256(canonical_json(readable.render(*WITH_A_NO, 2))).hexdigest() == (
        "b938bf6738c21dbe7329e4e1f37ee276d3c63eb55525549a2c2880198cec3a12")


def test_a_package_that_answers_no_question_looks_as_it_did() -> None:
    """The pages that #450 pinned, for a package without what #451 can add to one."""
    assert hashlib.sha256(canonical_json(_render(_before(MANIFEST), 1))).hexdigest() == (
        "4831793ef077eb550cc9b4483d2d260896aed90b74aefa0a764914a9befe6f45")


def test_a_check_that_compared_nothing_again_says_so_in_one_line() -> None:
    line = "In this check nothing was compared again"
    manifest = copy.deepcopy(MANIFEST)
    assert line not in str(_render(manifest))
    for item in manifest["items"]:
        for evidence in item["evidence"]:
            evidence["from_check"] = 1
    assert [page.count(line) for page in _render(manifest).values()] == [1, 1]
    assert line not in str(_render(_before(MANIFEST)))


def test_only_the_very_pages_that_the_manifest_names_are_shown() -> None:
    manifest = {**MANIFEST, "pages": readable.listed(MANIFEST, ASKED)}
    assert _of(manifest) == _render(MANIFEST)
    assert _of(MANIFEST) is None  # from before there were pages
    assert _of({**manifest, "score": 1}) is None
    assert _of({**manifest, "pages": {**manifest["pages"], "layout": 99}}) is None
