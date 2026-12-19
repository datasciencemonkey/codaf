"""TDD (#187): validating an untrusted skill bundle (upload, git tarball) before approval."""

from __future__ import annotations

import gzip
import io
import stat
import tarfile
import zipfile

import pytest

from codaf.skills.bundle import (
    MAX_FILE_BYTES,
    MAX_FILES,
    SkillBundleError,
    bundle_from_directory,
    bundle_from_tarball,
    bundle_from_zip,
    validate_bundle,
)
from codaf.skills.databricks import ALL_DATABRICKS_SKILLS, DATABRICKS_SKILLS_ROOT
from codaf.skills.partner import ALL_PARTNER_SKILLS, PARTNER_SKILLS_ROOT

GOOD_MD = b"---\nname: pf-hello\ndescription: Says hello.\n---\n# pf-hello\nSay hello.\n"


def _zip(entries: list[tuple[str, bytes, int]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            zf.writestr(info, data)
    return buf.getvalue()


REG = stat.S_IFREG | 0o644


def test_zip_upload_with_one_top_folder_becomes_a_bundle() -> None:
    bundle = bundle_from_zip(
        _zip([("pf-hello/SKILL.md", GOOD_MD, REG), ("pf-hello/references/a.md", b"A\n", REG)])
    )
    assert (bundle.name, bundle.description) == ("pf-hello", "Says hello.")
    assert sorted(bundle.files) == ["SKILL.md", "references/a.md"]
    again = bundle_from_zip(_zip([("references/a.md", b"A\n", REG), ("SKILL.md", GOOD_MD, REG)]))
    assert again.sha256 == bundle.sha256
    with pytest.raises(SkillBundleError, match="no SKILL.md"):
        bundle_from_zip(_zip([("README.md", b"no skill\n", REG)]))
    litter = bundle_from_zip(_zip([("SKILL.md", GOOD_MD, REG), (".gitignore", b"x", REG),
                                   ("__MACOSX/._SKILL.md", b"\0", REG)]))
    assert sorted(litter.files) == ["SKILL.md"]  # dotfiles and zip litter are skipped


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        ([("../evil.md", b"x", REG)], "unsafe path"),
        ([("/etc/passwd", b"x", REG)], "unsafe path"),
        ([("a\\..\\b.md", b"x", REG)], "unsafe path"),
        ([("notes.md", "ok \u202e evil".encode(), REG)], "control or bidi"),
        ([("notes.md", "ok \U000e0049\U000e0047 \u200b".encode(), REG)], "control or bidi"),
        ([("SKILL.md", GOOD_MD, REG)], "duplicate path"),
        ([("link.md", b"/etc/passwd", stat.S_IFLNK | 0o777)], "symlink"),
        ([("run.sh", b"#!/bin/sh\n", stat.S_IFREG | 0o755)], "executable"),
        ([("tool.bin", b"\x7fELF\x02\x01\x00", REG)], "binary"),
        ([("fake.png", b"not a png", REG)], "not a png image"),
        ([("big.md", b"x" * (MAX_FILE_BYTES + 1), REG)], "KiB"),
        ([(f"f{i}.md", b"x", REG) for i in range(MAX_FILES + 1)], "at most"),
    ],
)
@pytest.mark.filterwarnings("ignore:Duplicate name")  # zipfile warns while writing the test zip
def test_zip_upload_refuses_hostile_entries(
    entries: list[tuple[str, bytes, int]], message: str
) -> None:
    with pytest.raises(SkillBundleError, match=message):
        bundle_from_zip(_zip([("SKILL.md", GOOD_MD, REG), *entries]))


def test_zip_bomb_stops_at_the_file_cap() -> None:
    """A tiny compressed entry that inflates past the cap is refused while reading."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("SKILL.md", GOOD_MD)
        zf.writestr("bomb.md", b"a" * (64 * MAX_FILE_BYTES))
    data = buf.getvalue()
    assert len(data) < MAX_FILE_BYTES
    with pytest.raises(SkillBundleError, match="KiB"):
        bundle_from_zip(data)


@pytest.mark.parametrize(
    ("skill_md", "message"),
    [
        (b"# no frontmatter\n", "frontmatter"),
        (b"---\nname: pf\n", "not closed"),
        (b"---\n- a list\n---\n", "mapping"),
        (b"---\nname: Bad_Name\ndescription: x\n---\n", "lowercase"),
        (b"---\nname: pf-x\ndescription: '  '\n---\n", "must not be empty"),
        (b"---\nname: pf-x\ndescription: \"ok \\u202e evil\"\n---\n", "bidi"),
        (b"---\na: &x [1, 2]\nb: *x\nname: pf-x\ndescription: y\n---\n", "anchors"),
        (b"---\nname: [unclosed\n---\n", "valid YAML"),
        (b"---\nname: x\nn: " + b"[" * 5000 + b"\n---\n", "valid YAML"),
        (b"---\nname: pf-x\ndescription: y\nhooks: {}\n---\n", "may not set hooks"),
    ],
    # Explicit ids: a bytes value becomes the test id (5 KB here; see test_skill_sources_187)
    ids=["no-frontmatter", "unclosed", "list", "bad-name", "blank-description", "bidi",
         "anchors", "bad-yaml", "deep-yaml", "hooks-key"],
)
def test_skill_md_frontmatter_is_checked(skill_md: bytes, message: str) -> None:
    with pytest.raises(SkillBundleError, match=message):
        validate_bundle({"SKILL.md": skill_md})


def _tarball(entries: list[tarfile.TarInfo | tuple[str, bytes]]) -> io.BytesIO:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for entry in entries:
            if isinstance(entry, tarfile.TarInfo):
                tar.addfile(entry)
            else:
                info = tarfile.TarInfo(entry[0])
                info.size = len(entry[1])
                info.mode = 0o644
                tar.addfile(info, io.BytesIO(entry[1]))
    return io.BytesIO(gzip.compress(raw.getvalue()))


def test_git_tarball_keeps_only_the_skill_folder_and_refuses_links_in_it() -> None:
    outside = tarfile.TarInfo("repo-abc/other/link")
    outside.type = tarfile.SYMTYPE
    outside.linkname = "/etc/passwd"
    base = [
        ("repo-abc/README.md", b"repo\n"),
        outside,
        ("repo-abc/skills/pf-hello/SKILL.md", GOOD_MD),
        ("repo-abc/skills/pf-hello/notes.md", b"n\n"),
        ("repo-abc/skills/pf-hello/.github/x.yml", b"y\n"),
        ("repo-abc/.claude/skills/pf-hello/SKILL.md", GOOD_MD),
    ]
    bundle = bundle_from_tarball(_tarball(base), "skills/pf-hello")
    assert sorted(bundle.files) == ["SKILL.md", "notes.md"]
    assert sorted(bundle_from_tarball(_tarball(base), ".claude/skills/pf-hello").files) == [
        "SKILL.md"]

    inside = tarfile.TarInfo("repo-abc/skills/pf-hello/hard")
    inside.type = tarfile.LNKTYPE
    inside.linkname = "repo-abc/README.md"
    with pytest.raises(SkillBundleError, match="link"):
        bundle_from_tarball(_tarball([*base, inside]), "skills/pf-hello")
    for bad in ("skills/../etc", ".git/hooks"):
        with pytest.raises(SkillBundleError, match="unsafe path"):
            bundle_from_tarball(_tarball(base), bad)


def test_git_tarball_decompression_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    import codaf.skills.bundle as bundle_mod

    monkeypatch.setattr(bundle_mod, "MAX_TARBALL_DECOMPRESSED_BYTES", 64 * 1024)
    big = ("repo-abc/data.bin", b"\0" * (256 * 1024))
    with pytest.raises(SkillBundleError, match="too large"):
        bundle_from_tarball(_tarball([big, ("repo-abc/SKILL.md", GOOD_MD)]))


def test_every_vendored_skill_passes_the_same_validation() -> None:
    roots = [(DATABRICKS_SKILLS_ROOT, s) for s in ALL_DATABRICKS_SKILLS]
    roots += [(PARTNER_SKILLS_ROOT, s) for s in ALL_PARTNER_SKILLS]
    for root, skill in roots:
        bundle_from_directory(root / skill)
