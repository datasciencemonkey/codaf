"""TDD (#181): the vendored worker skills (Databricks, Partner AI Dev-Kit) and track mapping."""

from __future__ import annotations

import hashlib
import io
import re
import tarfile
from pathlib import Path

import pytest

from codaf.skills import archive, databricks, partner
from codaf.skills.partner import Track

ROOT = Path(__file__).resolve().parents[1]
PIN = "16d7c18a823c75c60b5df07fcdf07847259e20e3"
DATABRICKS_PIN = "be3d63652d5eb42da856acd925858cec15d5d089"
NOTICE_HEADER = (
    b"# Vendored from github.com/databricks-solutions/partner-ai-dev-kit at commit\n"
    b"# 16d7c18a823c75c60b5df07fcdf07847259e20e3, file mcp/tools/validator.py.\n"
    b"# Copyright (2026) Databricks, Inc. Subject to the Databricks License: see LICENSE.md and\n"
    b"# NOTICE.txt in this directory.\n"
    b"# MODIFIED by PartyFact (datasciencemonkey/codaf #181): only these six comment lines were "
    b"added;\n"
    b"# everything below is byte-for-byte upstream. Re-sync with skills/partner/VENDORED.md.\n"
)
# sha256 of upstream mcp/tools/validator.py at PIN (recorded in skills/partner/VENDORED.md).
VALIDATOR_UPSTREAM_SHA256 = "5162c28f384943613b10cd2b5a673662c17f729d9f987298ab9539f8d2259f73"

ALL_18 = (
    "adding-databricks-connector", "build-report", "connector-structure", "connector-testing",
    "databricks-connect", "go-sdk", "go-sql-driver", "java-jdbc", "java-sdk",
    "nodejs-sql-driver", "python-dbconnect", "python-sdk", "python-sql-connector",
    "python-sqlalchemy", "rest-api", "telemetry-attribution", "testing", "u2m",
)


@pytest.mark.parametrize(
    ("track", "skills"),
    [
        (Track.CONNECTED_ISV, ALL_18),
        (Track.BUILT_ON, ALL_18),
        (Track.MCPM, ("build-report", "connector-testing", "python-sdk", "python-sql-connector",
                      "rest-api", "telemetry-attribution", "testing", "u2m")),
        (Track.DELTA_SHARING, ("build-report", "connector-testing", "go-sdk", "java-sdk",
                               "python-sdk", "rest-api", "telemetry-attribution", "testing",
                               "u2m")),
    ],
)
def test_each_track_maps_to_its_skill_bundle(track: Track, skills: tuple[str, ...]) -> None:
    assert partner.TRACK_SKILLS[track] == skills


@pytest.mark.parametrize(("track", "ok"), [("mcpm", True), (None, True), ("pirr", False)])
def test_factory_config_accepts_only_known_tracks(track: str | None, ok: bool) -> None:
    from pydantic import ValidationError

    from codaf.db.repos import FactoryConfig

    if ok:
        assert FactoryConfig(intent="i", repo="acme/c", track=track).track == track
    else:
        with pytest.raises(ValidationError):
            FactoryConfig(intent="i", repo="acme/c", track=track)


def test_vendored_trees_hold_exactly_the_pinned_skills() -> None:
    for root, names, pin in (
        (partner.PARTNER_SKILLS_ROOT, partner.ALL_PARTNER_SKILLS, PIN),
        (databricks.DATABRICKS_SKILLS_ROOT, databricks.ALL_DATABRICKS_SKILLS, DATABRICKS_PIN),
    ):
        assert tuple(sorted(p.name for p in root.iterdir() if p.is_dir())) == names
        assert all((root / s / "SKILL.md").is_file() for s in names)
        assert pin in (root / "VENDORED.md").read_text(encoding="utf-8")
    assert partner.ALL_PARTNER_SKILLS == ALL_18 and len(databricks.ALL_DATABRICKS_SKILLS) == 39
    header = (ROOT / "backend/codaf/evidence/pwaf/validator.py").read_text().splitlines()[:6]
    assert PIN in "\n".join(header)
    for licence, notice in (
        (partner.PARTNER_SKILLS_ROOT / "LICENSE.md", "NOTICE.txt"),
        (ROOT / "backend/codaf/evidence/pwaf/LICENSE.md", "NOTICE.txt"),
        (databricks.DATABRICKS_SKILLS_ROOT / "LICENSE", "NOTICE"),
    ):
        assert re.search(r"Databricks License|DB license", licence.read_text())
        assert licence.with_name(notice).is_file()


@pytest.mark.parametrize(
    ("track", "partner_skills"),
    # #334: a run with no track (every run started from chat) gets the whole Dev-Kit
    [(None, ALL_18), (Track.MCPM, partner.TRACK_SKILLS[Track.MCPM])],
)
def test_every_worker_gets_the_databricks_skills_plus_its_track(
    track: Track | None, partner_skills: tuple[str, ...]
) -> None:
    sources = archive.worker_skill_sources(track)
    assert sources[0] == (databricks.DATABRICKS_SKILLS_ROOT, databricks.ALL_DATABRICKS_SKILLS)
    assert sources[1:] == ((partner.PARTNER_SKILLS_ROOT, partner_skills),)


@pytest.mark.parametrize("root", [partner.PARTNER_SKILLS_ROOT, databricks.DATABRICKS_SKILLS_ROOT])
def test_vendored_files_are_byte_for_byte_upstream(root: Path) -> None:
    """UPSTREAM.sha256 was generated from the pinned upstream clone (VENDORED.md recipe)."""
    manifest = {}
    for line in (root / "UPSTREAM.sha256").read_text().splitlines():
        digest, rel = line.split("  ", 1)
        manifest[rel] = digest
    local = {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file() and p.name not in {"VENDORED.md", "UPSTREAM.sha256"}
    }
    assert local == manifest
    assert not [p for p in root.rglob("*") if p.is_symlink()]


def test_vendored_validator_is_upstream_below_its_six_line_notice() -> None:
    pwaf = ROOT / "backend/codaf/evidence/pwaf"
    lines = (pwaf / "validator.py").read_bytes().split(b"\n")
    assert b"\n".join(lines[:6]) + b"\n" == NOTICE_HEADER  # exact: no hidden \r statements
    body = b"\n".join(lines[6:])
    assert hashlib.sha256(body).hexdigest() == VALIDATOR_UPSTREAM_SHA256
    assert VALIDATOR_UPSTREAM_SHA256 in (partner.PARTNER_SKILLS_ROOT / "VENDORED.md").read_text()
    for name in ("LICENSE.md", "NOTICE.txt"):
        assert (pwaf / name).read_bytes() == (partner.PARTNER_SKILLS_ROOT / name).read_bytes()


def test_every_bundle_carries_the_vendored_skills_its_skills_link_to() -> None:
    link = re.compile(r"\]\(\.\./([^/)]+)/")
    for track in (None, *Track):
        skills = partner.partner_skills(track)
        for skill in skills:
            for md in (partner.PARTNER_SKILLS_ROOT / skill).rglob("*.md"):
                targets = set(link.findall(md.read_text(encoding="utf-8")))
                missing = (targets & set(ALL_18)) - set(skills)
                assert not missing, f"{track}: {md.name} in {skill} links to {missing}"


def _members(data: bytes) -> dict[str, tarfile.TarInfo]:
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        return {m.name: m for m in tar.getmembers()}


def test_worker_archive_is_deterministic_and_holds_only_its_skills() -> None:
    built = archive.build_worker_skills_archive(Track.MCPM)
    assert built.data == archive.build_worker_skills_archive(Track.MCPM).data
    members = _members(built.data)
    expected = {*databricks.ALL_DATABRICKS_SKILLS, *partner.TRACK_SKILLS[Track.MCPM]}
    assert {n.split("/")[0] for n in members} == expected == set(built.skills)
    for m in members.values():
        assert m.isfile() or m.isdir()
        assert (m.uid, m.gid, m.mtime) == (0, 0, 0)
        assert m.mode == (0o644 if m.isfile() else 0o755)
    original = (partner.PARTNER_SKILLS_ROOT / "u2m/SKILL.md").read_bytes()
    assert built.files["u2m/SKILL.md"] == original
    assert set(built.files) == {n for n, m in members.items() if m.isfile()}


@pytest.mark.parametrize("plant", ["symlink", "oversize", "duplicate"])
def test_skills_archive_refuses_a_bad_source(tmp_path: Path, plant: str) -> None:
    skill = tmp_path / "u2m"
    skill.mkdir()
    (skill / "SKILL.md").write_text("ok")
    sources: tuple[archive.SkillSource, ...] = ((tmp_path, ("u2m",)),)
    if plant == "symlink":
        (skill / "creds.md").symlink_to("/etc/hostname")
    elif plant == "oversize":
        (skill / "big.md").write_bytes(b"x" * (archive.MAX_SKILL_FILE_BYTES + 1))
    else:
        sources = (*sources, (partner.PARTNER_SKILLS_ROOT, ("u2m",)))
    with pytest.raises(ValueError, match="u2m"):
        archive.build_skills_archive(sources)
