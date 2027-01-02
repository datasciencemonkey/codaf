"""#568: one skill for each partner type, each line traced to a checklist item and its page.

#614: a type's SKILL.md may point to reference files beside it; the rules for them are in the
docstring of ``codaf.validation.interview_skills``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from functools import lru_cache
from pathlib import Path

import pytest

from codaf.skills.archive import (
    build_skills_archive,
    build_worker_skills_archive,
    vendored_skill_files,
)
from codaf.skills.builtin import builtin_skills
from codaf.skills.bundle import parse_frontmatter
from codaf.skills.partner import ALL_PARTNER_SKILLS, Track
from codaf.validation import interview_skills
from codaf.validation.checklist import TRACKS, Checklist, current_version, load_checklist
from codaf.validation.interview_skills import (
    FIRST_TALK,
    FOLDERS,
    REFERENCES,
    VALIDATION_SKILLS_ROOT,
    skill_reference,
    skill_references,
    skill_text,
)

PWAF = "https://isvpartners.databricks.com/docs/"
# Pages a skill links although its own checklist does not, each with the reason
OTHER_PAGES = {
    PWAF + "isv-partners/integration-requirements#mcp-integration":
        "mcp: says that an agent which uses Databricks is a connected product, not an MCP server",
}
OWN_ADVICE = "## Our own advice (not from a Databricks page)"
MOST_WORDS = 900
REFERENCE_WORDS = 1_500
CODE = re.compile(r"`([^`\n]+)`")
LINK = re.compile(r"\]\(([^)\s]+)\)")
# Only the checklist and fixed code say what counts
VERDICTS = re.compile(
    r"\b(?:must\w*|requir\w*|mandatory|compulsory|obligatory|optional\w*|scor\w+|points?|"
    r"pass(?:es|ed)?|fail(?:s|ed|ure)?|eligible|certif\w+|verified|approved|needs? to|ha(?:s|ve) to"
    r"|should|needed|necessary|expect\w*|counts|(?:not|n't) count|half|full marks)\b", re.I,
)

# One line of the list that ends SKILL.md: a reference file and when to read it
LISTED = re.compile(r"- \[([a-z-]+\.md)\]\(\1\): \S.*")

every_type = pytest.mark.parametrize("track", TRACKS)
every_skill = pytest.mark.parametrize("track", [None, *TRACKS])


def _checklist(track: str) -> Checklist:
    return load_checklist(track, current_version(track))[0]


def _pages(track: str | None) -> set[str]:
    """The pages a skill may link: its checklist's (all four for the first talk) and OTHER_PAGES."""
    sources = {i.source_url for t in ([track] if track else TRACKS) for i in _checklist(t).items}
    return sources | {url.partition("#")[0] for url in sources} | set(OTHER_PAGES)


@lru_cache(maxsize=1)
def _looks_like_an_id() -> re.Pattern[str]:
    """An item's type and a dot, or a question's first word and an underscore, of any checklist."""
    ids = [r.id for t in TRACKS for c in [_checklist(t)] for r in (*c.items, *c.facts)]
    items = sorted({i.partition(".")[0] for i in ids if "." in i})
    facts = sorted({i.partition("_")[0] for i in ids if "." not in i})
    return re.compile(rf"(?:{'|'.join(items)})(?:\.\w+)+|(?:{'|'.join(facts)})(?:_\w+)+")


def _reference_problems(folder: Path, track: str | None) -> list[str]:
    """What breaks the rules for the reference files of one skill folder (#614), one line each."""
    files = {rel.partition("/")[2]: data.decode() for rel, data in
             vendored_skill_files(folder.parent, folder.name)}
    skill = files.pop("SKILL.md")
    problems: list[str] = []
    references: set[str] = set()
    for name, text in sorted(files.items()):
        if track is None or name not in REFERENCES:
            problems.append(f"{name}: not one of this skill's reference names")
            continue
        references.add(name)
        if not text.startswith("# "):
            problems.append(f"{name}: does not start with a `# ` heading")
        if len(text.split()) > REFERENCE_WORDS:
            problems.append(f"{name}: more than {REFERENCE_WORDS} words ({len(text.split())})")
        if verdicts := [m.group() for m in VERDICTS.finditer(LINK.sub("]", CODE.sub("", text)))]:
            problems.append(f"{name}: says what counts: {verdicts}")
        if foreign := sorted(set(LINK.findall(text)) - _pages(track)):
            problems.append(f"{name}: links pages the checklist does not have: {foreign}")
        checklist = _checklist(track)
        known = {r.id for r in (*checklist.items, *checklist.facts)}
        named = {n for n in CODE.findall(text) if _looks_like_an_id().fullmatch(n)}
        if unknown := sorted(named - known):
            problems.append(f"{name}: names ids the checklist does not have: {unknown}")
    listed: list[str] = []
    for line in reversed(skill.strip().splitlines()):
        if not (match := LISTED.fullmatch(line)):
            break
        listed.insert(0, match.group(1))
    problems += [f"{name}: no line for it at the end of SKILL.md"
                 for name in sorted(references - set(listed))]
    problems += [f"SKILL.md links {link}, which is not a reference file here"
                 for link in LINK.findall(skill) if "://" not in link and link not in references]
    return problems


def _carried(root: Path, files: Iterable[bytes]) -> list[str]:
    """The files of the skills under ``root``, SKILL.md and reference files, found in ``files``."""
    ours = {data: rel for folder in sorted(p.name for p in root.iterdir())
            for rel, data in vendored_skill_files(root, folder)}
    return sorted(ours[data] for data in set(files) if data in ours)


def _bullets(text: str) -> list[str]:
    """Each list line with the lines indented under it."""
    return re.findall(r"^- .*(?:\n +.*)*", text, re.M)


@every_type
def test_every_question_and_item_of_the_type_is_named_once(track: str) -> None:
    checklist = _checklist(track)
    named = Counter(CODE.findall(skill_text(track)))
    for dev_kit in ALL_PARTNER_SKILLS:
        named.pop(dev_kit, None)
    # So a missing, repeated or unknown id, and one of another type, all show up here
    assert named == Counter(row.id for row in (*checklist.items, *checklist.facts))


@every_type
def test_every_item_stands_beside_its_own_page_before_our_advice(track: str) -> None:
    from_pages, advice = skill_text(track).split(OWN_ADVICE)
    items = {i.id: i for i in _checklist(track).items}
    seen = set()
    for bullet in _bullets(from_pages):
        ids = CODE.findall(bullet)
        assert len(ids) == 1, f"no checklist item, or more than one: {bullet}"
        assert LINK.findall(bullet)[:1] == [items[ids[0]].source_url], ids[0]
        seen.add(ids[0])
    assert seen == set(items)
    assert "\n## " not in advice, "our own advice is the last part"


@every_type
def test_what_to_show_in_the_video_can_be_seen_in_one(track: str) -> None:
    items = {i.id: i for i in _checklist(track).items}
    parts = re.split(r"^## ", skill_text(track), flags=re.M)
    shown = [n for p in parts if p.startswith("In the video") for n in CODE.findall(p)]
    drawn = [n for p in parts if p.startswith("In the diagram") for n in CODE.findall(p)]
    assert shown and drawn
    for ids, source in ((shown, "demo"), (drawn, "diagram")):
        wrong = [i for i in ids if not any(source in group for group in items[i].proof)]
        assert not wrong, f"a {source} cannot show {wrong}"


@every_skill
def test_every_linked_page_is_one_of_the_checklist(track: str | None) -> None:
    links = LINK.findall(skill_text(track))
    assert links
    # Its own reference files are checked in test_the_reference_files_keep_the_rules
    assert sorted(set(links) - _pages(track) - set(skill_references(track))) == []


@every_skill
def test_no_skill_says_what_is_required(track: str | None) -> None:
    prose = LINK.sub("]", CODE.sub("", skill_text(track)))
    assert [m.group() for m in VERDICTS.finditer(prose)] == []


def test_the_first_talk_names_the_four_types_and_nothing_else() -> None:
    text = skill_text(None)
    assert Counter(CODE.findall(text)) == Counter(TRACKS)
    assert text.count(OWN_ADVICE) == 1


@every_skill
def test_a_skill_is_short_and_readable(track: str | None) -> None:
    folder = FOLDERS[track] if track else FIRST_TALK
    raw = dict(vendored_skill_files(VALIDATION_SKILLS_ROOT, folder))[f"{folder}/SKILL.md"].decode()
    assert len(raw.split()) <= MOST_WORDS
    assert parse_frontmatter(raw)[0] == f"validation-{folder}"
    assert skill_text(track).startswith("# ")  # the agent gets no frontmatter


@every_skill
def test_the_reference_files_keep_the_rules(track: str | None) -> None:
    folder = VALIDATION_SKILLS_ROOT / (FOLDERS[track] if track else FIRST_TALK)
    assert _reference_problems(folder, track) == []


def test_a_type_that_does_not_exist_has_no_skill() -> None:
    with pytest.raises(LookupError):
        skill_text("../partner/u2m")
    with pytest.raises(LookupError):
        skill_references("../partner/u2m")


def test_no_sandbox_and_no_skill_list_gets_them() -> None:
    folders = {p.name for p in VALIDATION_SKILLS_ROOT.iterdir()}
    assert folders == {FIRST_TALK, *FOLDERS.values()}
    listed = {n for s in builtin_skills() for n in (s.skill_id, s.name)}
    assert not listed & (folders | {f"validation-{f}" for f in folders})
    readable = [d for s in builtin_skills() for _, d in vendored_skill_files(s.root, s.skill_id)]
    assert _carried(VALIDATION_SKILLS_ROOT, readable) == []
    for track in (None, *Track):
        archive = build_worker_skills_archive(track)
        assert not folders & set(archive.skills)
        assert _carried(VALIDATION_SKILLS_ROOT, archive.files.values()) == []


# A made-up skill folder, so that each rule for reference files is seen to fire (#614)
PAGE = "https://isvpartners.databricks.com/docs/isv-partners/integration-requirements"
MADE_UP_SKILL = f"""---
name: validation-connected-isv
description: A made-up skill for a test.
---

# Connected product

The product [connects to a customer's Databricks]({PAGE}).

{OWN_ADVICE}

- [video.md](video.md): when you watch the demo video.
- [asking.md](asking.md): when something is still open.
"""


@pytest.fixture
def made_up(tmp_path: Path) -> Path:
    """A skill for connected products with two reference files that keep every rule."""
    folder = tmp_path / FOLDERS["connected_isv"]
    folder.mkdir()
    (folder / "SKILL.md").write_text(MADE_UP_SKILL)
    video = f"# In the video\n\n- `connected.demo` [page]({PAGE}): a first query.\n"
    (folder / "video.md").write_text(video)
    (folder / "asking.md").write_text("# Asking\n\nFor `uses_sql`, ask how it reads the data.\n")
    return folder


def _add(name: str, text: str, *, before: bool = False) -> Callable[[Path], None]:
    def add(folder: Path) -> None:
        old = (folder / name).read_text() if (folder / name).exists() else ""
        (folder / name).write_text(text + old if before else old + text)
    return add


def _unlist(name: str) -> Callable[[Path], None]:
    def unlist(folder: Path) -> None:
        skill = folder / "SKILL.md"
        skill.write_text("".join(line for line in skill.read_text().splitlines(keepends=True)
                                 if f"[{name}]" not in line))
    return unlist


BREAKS: dict[str, tuple[Callable[[Path], None], str]] = {
    "a name that is not on the list": (
        _add("Notes.md", "# Notes\n"), "Notes.md: not one of this skill's reference names"),
    "front matter": (
        _add("video.md", "---\nname: video\n---\n", before=True),
        "video.md: does not start with a `# ` heading"),
    "too long": (_add("asking.md", " word" * REFERENCE_WORDS), "asking.md: more than 1500 words"),
    "a verdict word": (_add("video.md", "It is required.\n"), "video.md: says what counts"),
    "a page the checklist does not have": (
        _add("video.md", "[elsewhere](https://example.com/)\n"),
        "video.md: links pages the checklist does not have"),
    "an id the checklist does not have": (
        _add("asking.md", "Then `connected.made_up`.\n"),
        "asking.md: names ids the checklist does not have: ['connected.made_up']"),
    "a file SKILL.md does not point to": (
        _unlist("asking.md"), "asking.md: no line for it at the end of SKILL.md"),
    "the list is not at the end": (
        _add("SKILL.md", "\nThat is all.\n"), "video.md: no line for it at the end of SKILL.md"),
    "a link to a file that is not there": (
        _add("SKILL.md", "- [diagram.md](diagram.md): when you look at the diagram.\n"),
        "SKILL.md links diagram.md, which is not a reference file here"),
}


@pytest.mark.parametrize(("breaking", "problem"), BREAKS.values(), ids=BREAKS)
def test_each_rule_for_reference_files_fires(
    made_up: Path, breaking: Callable[[Path], None], problem: str
) -> None:
    assert _reference_problems(made_up, "connected_isv") == []
    breaking(made_up)
    problems = _reference_problems(made_up, "connected_isv")
    assert any(p.startswith(problem) for p in problems), problems


def test_the_first_talk_has_no_reference_files(made_up: Path) -> None:
    first_talk = made_up.rename(made_up.with_name(FIRST_TALK))
    assert "video.md: not one of this skill's reference names" in _reference_problems(
        first_talk, None)


def test_a_reference_file_in_a_sandbox_would_be_found(made_up: Path) -> None:
    archive = build_skills_archive(((made_up.parent, (made_up.name,)),))
    assert "connected-isv/video.md" in _carried(made_up.parent, archive.files.values())


@pytest.fixture
def reads_made_up(made_up: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The module reads the made-up skill folder in place of the real ones."""
    cached = (skill_text, skill_references, skill_reference)
    for read in cached:
        read.cache_clear()
    monkeypatch.setattr(interview_skills, "VALIDATION_SKILLS_ROOT", made_up.parent)
    yield made_up
    for read in cached:
        read.cache_clear()


def test_a_reference_file_is_read_only_by_its_name_on_the_list(reads_made_up: Path) -> None:
    skill = reads_made_up / "SKILL.md"
    skill.write_text(skill.read_text().replace(
        "The product", "Like [the first talk](../first-talk/SKILL.md), the product"))
    assert skill_references("connected_isv") == ("video.md", "asking.md")
    assert skill_reference("connected_isv", "video.md").startswith("# In the video")
    assert "a first query" not in skill_text("connected_isv")  # the talk reads SKILL.md only
    for name in ("diagram.md", "SKILL.md", "../first-talk/SKILL.md", "./video.md",
                 str(reads_made_up / "video.md")):
        with pytest.raises(LookupError):
            skill_reference("connected_isv", name)
    with pytest.raises(LookupError):
        skill_reference("../partner/u2m", "video.md")
