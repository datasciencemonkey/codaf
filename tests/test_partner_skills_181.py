"""TDD (#181): the vendored Partner AI Dev-Kit skills and the track to skills mapping."""

from __future__ import annotations

import io
import re
import tarfile
from pathlib import Path

import pytest

from codaf.skills import partner
from codaf.skills.partner import Track

ROOT = Path(__file__).resolve().parents[1]
PIN = "16d7c18a823c75c60b5df07fcdf07847259e20e3"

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


def test_vendored_tree_holds_exactly_the_pinned_18_skills() -> None:
    vendored = sorted(p.name for p in partner.PARTNER_SKILLS_ROOT.iterdir() if p.is_dir())
    assert tuple(vendored) == ALL_18 == partner.ALL_PARTNER_SKILLS
    assert all((partner.PARTNER_SKILLS_ROOT / s / "SKILL.md").is_file() for s in ALL_18)
    assert PIN in (partner.PARTNER_SKILLS_ROOT / "VENDORED.md").read_text(encoding="utf-8")
    header = (ROOT / "backend/codaf/evidence/pwaf/validator.py").read_text().splitlines()[:6]
    assert PIN in "\n".join(header)
    for where in (partner.PARTNER_SKILLS_ROOT, ROOT / "backend/codaf/evidence/pwaf"):
        assert (where / "LICENSE.md").read_text().startswith("## DB license")
        assert (where / "NOTICE.txt").is_file()


def test_every_bundle_carries_the_vendored_skills_its_skills_link_to() -> None:
    link = re.compile(r"\]\(\.\./([^/)]+)/")
    for track, skills in partner.TRACK_SKILLS.items():
        for skill in skills:
            for md in (partner.PARTNER_SKILLS_ROOT / skill).rglob("*.md"):
                targets = set(link.findall(md.read_text(encoding="utf-8")))
                missing = (targets & set(ALL_18)) - set(skills)
                assert not missing, f"{track}: {md.name} in {skill} links to {missing}"


def _members(data: bytes) -> dict[str, tarfile.TarInfo]:
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        return {m.name: m for m in tar.getmembers()}


def test_skills_archive_is_deterministic_and_holds_only_the_bundle() -> None:
    archive = partner.build_skills_archive(Track.MCPM)
    assert archive.data == partner.build_skills_archive(Track.MCPM).data
    members = _members(archive.data)
    assert {n.split("/")[0] for n in members} == set(partner.TRACK_SKILLS[Track.MCPM])
    for m in members.values():
        assert m.isfile() or m.isdir()
        assert (m.uid, m.gid, m.mtime) == (0, 0, 0)
        assert m.mode == (0o644 if m.isfile() else 0o755)
    original = (partner.PARTNER_SKILLS_ROOT / "u2m/SKILL.md").read_bytes()
    assert archive.files["u2m/SKILL.md"] == original
    assert set(archive.files) == {n for n, m in members.items() if m.isfile()}


@pytest.mark.parametrize("plant", ["symlink", "oversize"])
def test_skills_archive_refuses_a_bad_source_file(tmp_path: Path, plant: str) -> None:
    skill = tmp_path / "u2m"
    skill.mkdir()
    (skill / "SKILL.md").write_text("ok")
    if plant == "symlink":
        (skill / "creds.md").symlink_to("/etc/hostname")
    else:
        (skill / "big.md").write_bytes(b"x" * (partner.MAX_SKILL_FILE_BYTES + 1))
    with pytest.raises(ValueError, match="u2m/"):
        partner.build_skills_archive(Track.MCPM, root=tmp_path, skills=("u2m",))
