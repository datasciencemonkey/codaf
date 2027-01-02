"""#568: one skill for each partner type, each line traced to a checklist item and its page."""

from __future__ import annotations

import re
from collections import Counter

import pytest

from codaf.skills.archive import build_worker_skills_archive, vendored_skill_files
from codaf.skills.builtin import builtin_skills
from codaf.skills.bundle import parse_frontmatter
from codaf.skills.partner import ALL_PARTNER_SKILLS, Track
from codaf.validation.checklist import TRACKS, Checklist, current_version, load_checklist
from codaf.validation.interview_skills import (
    FIRST_TALK,
    FOLDERS,
    VALIDATION_SKILLS_ROOT,
    skill_text,
)

PWAF = "https://isvpartners.databricks.com/docs/"
# Pages a skill links although its own checklist does not, each with the reason
OTHER_PAGES = {
    PWAF + "isv-partners/integration-requirements#mcp-integration":
        "mcp: says that an agent which uses Databricks is a connected product, not an MCP server",
}
OWN_ADVICE = "## Our own advice (not from a Databricks page)"
# One file each type, read by the agent and by the checks of the files: room for the know-how of
# every item and question (#614), still short enough to read in one go
MOST_WORDS = 4000
CODE = re.compile(r"`([^`\n]+)`")
LINK = re.compile(r"\]\(([^)\s]+)\)")
# Only the checklist and fixed code say what counts
VERDICTS = re.compile(
    r"\b(?:must\w*|requir\w*|mandatory|compulsory|obligatory|optional\w*|scor\w+|points?|"
    r"pass(?:es|ed)?|fail(?:s|ed|ure)?|eligible|certif\w+|verified|approved|needs? to|ha(?:s|ve) to"
    r"|should|needed|necessary|expect\w*|counts|(?:not|n't) count|half|full marks)\b", re.I,
)

every_type = pytest.mark.parametrize("track", TRACKS)
every_skill = pytest.mark.parametrize("track", [None, *TRACKS])


def _checklist(track: str) -> Checklist:
    return load_checklist(track, current_version(track))[0]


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
    sources = {i.source_url for t in ([track] if track else TRACKS) for i in _checklist(t).items}
    known = sources | {url.partition("#")[0] for url in sources} | set(OTHER_PAGES)
    links = LINK.findall(skill_text(track))
    assert links
    assert sorted(set(links) - known) == []


@every_skill
def test_no_skill_says_what_is_required(track: str | None) -> None:
    prose = LINK.sub("]", CODE.sub("", skill_text(track)))
    assert [m.group() for m in VERDICTS.finditer(prose)] == []


def test_the_first_talk_names_the_four_types_and_nothing_else() -> None:
    text = skill_text(None)
    assert Counter(CODE.findall(text)) == Counter(TRACKS)
    assert text.count(OWN_ADVICE) == 1


@every_skill
def test_a_skill_is_short_and_one_readable_file(track: str | None) -> None:
    folder = FOLDERS[track] if track else FIRST_TALK
    ((_, raw),) = vendored_skill_files(VALIDATION_SKILLS_ROOT, folder)
    assert len(raw.decode().split()) <= MOST_WORDS
    assert parse_frontmatter(raw.decode())[0] == f"validation-{folder}"
    assert skill_text(track).startswith("# ")  # the agent gets no frontmatter


def test_a_type_that_does_not_exist_has_no_skill() -> None:
    with pytest.raises(LookupError):
        skill_text("../partner/u2m")


def test_no_sandbox_and_no_skill_list_gets_them() -> None:
    folders = {p.name for p in VALIDATION_SKILLS_ROOT.iterdir()}
    assert folders == {FIRST_TALK, *FOLDERS.values()}
    listed = {n for s in builtin_skills() for n in (s.skill_id, s.name)}
    assert not listed & (folders | {f"validation-{f}" for f in folders})
    for track in (None, *Track):
        assert not folders & set(build_worker_skills_archive(track).skills)
