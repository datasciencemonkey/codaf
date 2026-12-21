"""One worker's skills as a deterministic archive for ``prepare_worker`` (issue #181).

Every worker gets the Databricks agent skills; a run with a track also gets that track's
partner skills, unless the owner turned the built-in skill pack off (#280). Both are fixed
PartyFact files from the repo (``skills/databricks``,
``skills/partner``): nothing from the run plan, the repo or the agent picks a file. The archive
holds regular files (0644) and directories (0755) only, owned 0:0 with mtime 0, gzip'd with
mtime 0, so the same inputs always give the same bytes and sha256.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import logging
import re
import stat
import tarfile
from dataclasses import dataclass
from pathlib import Path

from codaf.skills.databricks import ALL_DATABRICKS_SKILLS, DATABRICKS_SKILLS_ROOT
from codaf.skills.partner import ALL_PARTNER_SKILLS, PARTNER_SKILLS_ROOT, TRACK_SKILLS, Track

logger = logging.getLogger(__name__)

MAX_SKILL_FILE_BYTES = 512 * 1024
MAX_SKILLS_TOTAL_BYTES = 16 * 1024 * 1024
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_REL_PART_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

SkillSource = tuple[Path, tuple[str, ...]]
# #187: an owner-approved, published skill (validated by codaf.skills.bundle) from Lakebase.
AddedSkill = tuple[str, dict[str, bytes]]
# Every vendored skill's folder name, reserved in every archive (on or off, any track): an added
# skill never takes one.
BUILTIN_FOLDERS: frozenset[str] = frozenset((*ALL_DATABRICKS_SKILLS, *ALL_PARTNER_SKILLS))


@dataclass(frozen=True, slots=True)
class SkillsArchive:
    """``data`` is a .tar.gz; ``files`` maps ``<skill>/<rel>`` to the bytes it unpacks."""

    skills: tuple[str, ...]
    data: bytes
    files: dict[str, bytes]

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def worker_skill_sources(track: Track | None) -> tuple[SkillSource, ...]:
    """Databricks skills always; the track's partner skills when there is a track."""
    sources: list[SkillSource] = [(DATABRICKS_SKILLS_ROOT, ALL_DATABRICKS_SKILLS)]
    if track is not None:
        sources.append((PARTNER_SKILLS_ROOT, TRACK_SKILLS[Track(track)]))
    return tuple(sources)


def vendored_skill_files(root: Path, skill: str) -> list[tuple[str, bytes]]:
    """Every file of one vendored skill as ``(<skill>/<rel>, bytes)``, read safely.

    Raises ``ValueError`` for an unsafe name, a symlinked or missing folder, a symlink or special
    file anywhere in it, an unsafe file name, a file over ``MAX_SKILL_FILE_BYTES`` or no SKILL.md.
    The worker archive and the chat agent's built-in reads (``codaf.skills.builtin``) share it.
    """
    if not _SKILL_NAME_RE.fullmatch(skill):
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
        if not all(_REL_PART_RE.fullmatch(p) and p not in {".", ".."} for p in rel.split("/")):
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


def _added_files(name: str, files: dict[str, bytes]) -> dict[str, bytes] | None:
    """An added skill's ``<name>/<rel>`` files, or None if any part would be unsafe here."""
    if not _SKILL_NAME_RE.fullmatch(name) or "SKILL.md" not in files:
        return None
    out: dict[str, bytes] = {}
    for rel, data in files.items():
        parts = rel.split("/")
        if not all(_REL_PART_RE.fullmatch(p) and p not in {".", ".."} for p in parts):
            return None
        if len(data) > MAX_SKILL_FILE_BYTES:
            return None
        out[f"{name}/{rel}"] = data
    return out


def build_skills_archive(
    sources: tuple[SkillSource, ...],
    extra: tuple[AddedSkill, ...] = (),
    *,
    reserved: frozenset[str] = frozenset(),
) -> SkillsArchive:
    """Pack ``sources`` (and the owner's ``extra`` added skills) into one tree of ``<skill>/…``.

    Raises ``ValueError`` for a symlink, a special file, an unsafe name, an oversized file or a
    skill name found in two sources: the vendored trees are fixed, so any of these means one was
    tampered with (or a re-sync introduced a clash). An added skill never fails the archive: one
    whose name a vendored skill already uses, or that is unsafe or would pass the total cap, is
    left out (the vendored skill wins), and so is one under a ``reserved`` name.
    """
    files: dict[str, bytes] = {}
    names: list[str] = []
    for root, skills in sources:
        for skill in skills:
            if skill in names:
                raise ValueError(f"skill {skill!r} comes from two sources")
            names.append(skill)
            files.update(vendored_skill_files(root, skill))
    if sum(len(v) for v in files.values()) > MAX_SKILLS_TOTAL_BYTES:
        raise ValueError(f"worker skills exceed {MAX_SKILLS_TOTAL_BYTES} bytes")
    total = sum(len(v) for v in files.values())
    for name, added in extra:
        bundled = name in names or name in reserved
        entry = None if bundled else _added_files(name, added)
        size = sum(len(v) for v in entry.values()) if entry else 0
        if entry is None or total + size > MAX_SKILLS_TOTAL_BYTES:
            reason = ("bundled name" if bundled else "unsafe" if entry is None
                      else "over the archive cap")
            logger.warning("Added skill %s not packed for this worker (%s)", name[:64], reason)
            continue
        names.append(name)
        files.update(entry)
        total += size
    dirs = sorted({"/".join(rel.split("/")[: i + 1]) for rel in files
                   for i in range(rel.count("/"))})
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for d in dirs:
            tar.addfile(_tarinfo(d, is_dir=True))
        for rel in sorted(files):
            tar.addfile(_tarinfo(rel, size=len(files[rel])), io.BytesIO(files[rel]))
    data = gzip.compress(buf.getvalue(), compresslevel=6, mtime=0)
    return SkillsArchive(skills=tuple(names), data=data, files=files)


def build_worker_skills_archive(
    track: Track | None, extra: tuple[AddedSkill, ...] = (), *, builtin: bool = True
) -> SkillsArchive:
    """``builtin`` False (the owner's pack is off, #280): only the owner's added skills."""
    sources = worker_skill_sources(track) if builtin else ()
    return build_skills_archive(sources, extra, reserved=BUILTIN_FOLDERS)
