"""Track to skills mapping for workers (spec §10, issue #181).

The 18 Partner AI Dev-Kit skills are vendored flat under ``skills/partner/`` (pin, licence and
re-sync recipe: ``skills/partner/VENDORED.md``). They are fixed PartyFact files: a run's track
picks a bundle, and ``prepare_worker`` uploads it as one archive and unpacks it as
``sandbox-agent`` into ``~/.claude/skills`` and ``~/.agents/skills``. Nothing from the run plan,
the repo or the agent chooses a file.

Bundles. The dev-kit is the PWAF kit for partner integrations, so Connected ISV and Built-On get
all 18. MCPM (MCP servers calling Databricks) gets the Python and REST skills, auth, telemetry,
testing and the build report. Delta Sharing (PWAF) gets the SDK and REST skills a provider uses
to manage shares, plus the same auth, telemetry, testing and build-report skills. Skills link to
each other (``../<skill>/SKILL.md``); a test keeps each bundle closed under those links.
"""

from __future__ import annotations

import hashlib
import io
import re
import stat
import tarfile
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

PARTNER_SKILLS_ROOT = Path(__file__).resolve().parents[3] / "skills" / "partner"
"""``<app root>/skills/partner``: the app runs from its source tree (``PYTHONPATH=backend``)."""

MAX_SKILL_FILE_BYTES = 512 * 1024
MAX_SKILLS_ARCHIVE_BYTES = 8 * 1024 * 1024
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_REL_PART_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class Track(StrEnum):
    """The four validation tracks (spec §10). Values match the frontend ``Track`` ids."""

    CONNECTED_ISV = "connected_isv"
    MCPM = "mcpm"
    BUILT_ON = "built_on"
    DELTA_SHARING = "delta_sharing"


ALL_PARTNER_SKILLS: tuple[str, ...] = (
    "adding-databricks-connector",
    "build-report",
    "connector-structure",
    "connector-testing",
    "databricks-connect",
    "go-sdk",
    "go-sql-driver",
    "java-jdbc",
    "java-sdk",
    "nodejs-sql-driver",
    "python-dbconnect",
    "python-sdk",
    "python-sql-connector",
    "python-sqlalchemy",
    "rest-api",
    "telemetry-attribution",
    "testing",
    "u2m",
)

TRACK_SKILLS: dict[Track, tuple[str, ...]] = {
    Track.CONNECTED_ISV: ALL_PARTNER_SKILLS,
    Track.BUILT_ON: ALL_PARTNER_SKILLS,
    Track.MCPM: (
        "build-report",
        "connector-testing",
        "python-sdk",
        "python-sql-connector",
        "rest-api",
        "telemetry-attribution",
        "testing",
        "u2m",
    ),
    Track.DELTA_SHARING: (
        "build-report",
        "connector-testing",
        "go-sdk",
        "java-sdk",
        "python-sdk",
        "rest-api",
        "telemetry-attribution",
        "testing",
        "u2m",
    ),
}


@dataclass(frozen=True, slots=True)
class SkillsArchive:
    """One track's skills as a deterministic tar: ``files`` maps ``<skill>/<rel>`` to bytes."""

    track: Track
    skills: tuple[str, ...]
    data: bytes
    files: dict[str, bytes]

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def _skill_files(root: Path, skill: str) -> list[tuple[str, bytes]]:
    if not _SKILL_NAME_RE.match(skill):
        raise ValueError(f"unsafe skill name: {skill!r}")
    base = root / skill
    if base.is_symlink() or not base.is_dir():
        raise ValueError(f"{skill}/ is not a vendored skill directory")
    out: list[tuple[str, bytes]] = []
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(root).as_posix()
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            raise ValueError(f"{rel} is not a regular file")
        if not all(_REL_PART_RE.match(p) and p not in {".", ".."} for p in rel.split("/")):
            raise ValueError(f"{rel} has an unsafe name")
        data = path.read_bytes()
        if len(data) > MAX_SKILL_FILE_BYTES:
            raise ValueError(f"{rel} exceeds {MAX_SKILL_FILE_BYTES} bytes")
        out.append((rel, data))
    if f"{skill}/SKILL.md" not in {rel for rel, _ in out}:
        raise ValueError(f"{skill}/ has no SKILL.md")
    return out


def _tarinfo(name: str, *, size: int = 0, is_dir: bool = False) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE if is_dir else tarfile.REGTYPE
    info.mode = 0o755 if is_dir else 0o644
    info.size = size
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mtime = 0
    return info


def build_skills_archive(
    track: Track, *, root: Path | None = None, skills: Iterable[str] | None = None
) -> SkillsArchive:
    """The track's bundle as a tar of regular files (0644) and directories (0755) only.

    Raises ``ValueError`` for a symlink, a special file, an unsafe name or an oversized file:
    the vendored tree is fixed, so any of these means it was tampered with.
    """
    track = Track(track)
    base = root or PARTNER_SKILLS_ROOT
    names = tuple(skills) if skills is not None else TRACK_SKILLS[track]
    files: dict[str, bytes] = {}
    for skill in names:
        files.update(_skill_files(base, skill))
    dirs = sorted({"/".join(rel.split("/")[: i + 1]) for rel in files
                   for i in range(rel.count("/"))})
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for d in dirs:
            tar.addfile(_tarinfo(d, is_dir=True))
        for rel in sorted(files):
            tar.addfile(_tarinfo(rel, size=len(files[rel])), io.BytesIO(files[rel]))
    data = buf.getvalue()
    if len(data) > MAX_SKILLS_ARCHIVE_BYTES:
        raise ValueError(f"skills archive for {track.value} exceeds {MAX_SKILLS_ARCHIVE_BYTES} B")
    return SkillsArchive(track=track, skills=names, data=data, files=files)
