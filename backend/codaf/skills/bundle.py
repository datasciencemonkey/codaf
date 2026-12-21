"""Validate a skill bundle before the owner approves it for the UC skills schema (issue #187).

A bundle is ``{relative path: bytes}`` with ``SKILL.md`` at its root. Everything in it is
**untrusted** (an upload, a git repo or another UC schema): nothing here writes it to disk,
runs it, imports it or renders it. The checks:

* **Paths:** relative POSIX names made of ``[A-Za-z0-9_][A-Za-z0-9._-]*`` parts (no ``..``,
  no absolute path, no backslash, no dotfile, no ``.git``), at most ``MAX_DEPTH`` deep, unique
  case-insensitively. Archives are read in memory, so a zip-slip name has nowhere to land; it
  is still refused. Dotfiles, ``.git``/``.github`` trees and ``__MACOSX`` litter are skipped
  (never published) rather than failing the bundle.
* **Files:** regular files only (no symlink, hard link, device or directory entry with data), no
  executable bit, at most ``MAX_FILES`` files, ``MAX_FILE_BYTES`` each and ``MAX_TOTAL_BYTES``
  in all. Content must be UTF-8 text without NUL, or a PNG/JPEG/GIF image whose magic bytes
  match its suffix; anything else (an ELF, a jar, a wheel) is refused as binary. An added
  skill's text (every file that decodes as UTF-8, images included) has no hidden character
  (``first_hidden``: nothing the owner's review would have to show as a code point).
* **SKILL.md:** at most ``MAX_SKILL_MD_BYTES``, YAML frontmatter between ``---`` lines parsed
  with a safe loader that also refuses anchors and aliases (no alias bombs), a mapping with an
  agentskills.io ``name`` and a nonblank ``description`` without hidden characters.

Text files may be scripts (``.py``, ``.sh``): PartyFact never runs them. The main agent only
reads added skills through the Skills MCP (and the built-in ones from the app bundle, #264), and
the owner approves every added skill.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import re
import stat
import tarfile
import unicodedata
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

import yaml

MAX_FILES = 200
# Added skills are small enough that the owner can read every byte before approving (#187
# review): the preview shows every text file in full. 512 KiB per file is the worker archive's
# own cap, so an approved skill always reaches workers.
MAX_FILE_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 1024 * 1024
MAX_SKILL_MD_BYTES = 64 * 1024
# The base64 JSON body must fit the app's 1 MiB request cap (``config.max_body_bytes``).
MAX_ARCHIVE_BYTES = 700 * 1024
MAX_FRONTMATTER_BYTES = 16 * 1024
MAX_DEPTH = 8
MAX_PATH_CHARS = 255
MAX_NAME_CHARS = 64
MAX_DESCRIPTION_CHARS = 1024
# A git tarball is the whole repo, read as a stream: cap what we decompress, not just keep.
MAX_TARBALL_DECOMPRESSED_BYTES = 128 * 1024 * 1024
MAX_TARBALL_MEMBERS = 20_000

SKILL_MD = "SKILL.md"
# agentskills.io: lowercase letters, digits and single hyphens; no leading/trailing hyphen.
SKILL_NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_PART_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}")
_IMAGE_MAGIC: dict[str, tuple[bytes, ...]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
}
# Hidden in an added skill (#187, widened by #233): controls, format characters (bidi,
# zero-width, the BOM, Unicode tags), private use, unassigned, and the line/paragraph separators,
# plus every Default_Ignorable_Code_Point (Unicode DerivedCoreProperties.txt): fillers, joiners
# and variation selectors that draw nothing. Code point ranges keep this source printable ASCII.
# Cs: a lone surrogate never decodes from UTF-8, but a YAML escape ("\ud800") makes one
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cn", "Cs", "Zl", "Zp"})
_DEFAULT_IGNORABLE = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160),
    (0x17B4, 0x17B5), (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E),
    (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)
# Anything but tab, LF and printable ASCII: the only characters worth a closer look
_NOT_PLAIN = re.compile(r"[^\t\n -~]")


@dataclass(frozen=True, slots=True)
class BundleLimits:
    max_file: int
    max_total: int
    max_skill_md: int
    review: bool  # added skills: refuse hidden characters and agent-config frontmatter keys


ADDED_LIMITS = BundleLimits(MAX_FILE_BYTES, MAX_TOTAL_BYTES, MAX_SKILL_MD_BYTES, review=True)
# Vendored skills are fixed repo files; the worker archive's caps apply to them.
VENDORED_LIMITS = BundleLimits(512 * 1024, 16 * 1024 * 1024, 256 * 1024, review=False)
# Frontmatter keys that configure the agent rather than describe the skill (Claude Code reads
# them from ~/.claude/skills): an added skill may not carry them.
_AGENT_CONFIG_KEYS = frozenset({"hooks", "allowed-tools", "allowed_tools", "model"})


class SkillBundleError(ValueError):
    """The bundle failed validation. The message is fixed copy plus bundle paths only."""


@dataclass(frozen=True, slots=True)
class SkillBundle:
    """A validated bundle. ``name``/``description`` are untrusted text: show them as text."""

    name: str
    description: str
    files: dict[str, bytes]

    @property
    def total_bytes(self) -> int:
        return sum(len(v) for v in self.files.values())

    @property
    def sha256(self) -> str:
        """Over every (path, sha256(bytes)) in path order: what the owner approves."""
        h = hashlib.sha256()
        for path in sorted(self.files):
            h.update(path.encode() + b"\0" + hashlib.sha256(self.files[path]).digest())
        return h.hexdigest()

    @property
    def skill_md(self) -> str:
        return self.files[SKILL_MD].decode("utf-8")


class _NoAliasLoader(yaml.SafeLoader):
    """``SafeLoader`` without anchors/aliases, so a few bytes cannot expand into gigabytes."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise SkillBundleError("SKILL.md frontmatter must not use YAML aliases")
        event = self.peek_event()
        if getattr(event, "anchor", None):
            raise SkillBundleError("SKILL.md frontmatter must not use YAML anchors")
        return super().compose_node(parent, index)


# Emoji presentation bases outside So/Sm (emoji-variation-sequences.txt): double exclamation,
# exclamation question mark, information source, wavy dash, part alternation mark
_PRESENTATION_EXTRA = frozenset({0x203C, 0x2049, 0x2139, 0x3030, 0x303D})
_KEYCAP_BASES = frozenset(b"#*0123456789")


def _presents_previous(cp: int, prev: int | None, nxt: int | None) -> bool:
    """U+FE0E/U+FE0F that presents the character before it: after a symbol (So/Sm, or one of
    ``_PRESENTATION_EXTRA``) in the emoji ranges, or inside a keycap (``#``, ``*`` or a digit,
    then U+20E3).

    A narrowing of the Agent sheet's ``presentsPrevious``
    (``frontend/src/floor/agentSheetText.ts``), which also lets a selector follow any digit,
    ``#``, ``*``, punctuation or letter in U+2000-U+32FF and anything from U+1F000 (#233
    review: a covert channel on every heading, bullet and curly quote). Never widen it past
    that function: whatever the review would chip must stay refused."""
    if cp not in (0xFE0E, 0xFE0F) or prev is None:
        return False
    if prev in _KEYCAP_BASES:
        return nxt == 0x20E3
    in_ranges = prev in (0xA9, 0xAE) or 0x2000 <= prev < 0x3300 or 0x1F000 <= prev <= 0x1FAFF
    return in_ranges and (
        prev in _PRESENTATION_EXTRA or unicodedata.category(chr(prev)) in {"So", "Sm"}
    )


def _is_hidden(ch: str, prev: str | None, nxt: str | None) -> bool:
    cp = ord(ch)
    if unicodedata.category(ch) in _HIDDEN_CATEGORIES:
        return True
    if any(lo <= cp <= hi for lo, hi in _DEFAULT_IGNORABLE):
        return not _presents_previous(cp, ord(prev) if prev else None, ord(nxt) if nxt else None)
    return False


def first_hidden(text: str) -> tuple[int, int] | None:
    """``(line, code point)`` of the first character the owner could not see in the review but
    the model would still read, or None.

    The Agent sheet's review shows each such character as a code point chip (``revealFile`` in
    ``frontend/src/floor/agentSheetText.ts``). Everything it chips is refused here, so an added
    skill never reaches the review with one: a CRLF line end, tab and LF pass; a lone CR, form
    feed, zero-width joiner and BOM (even a leading one) do not. Beyond the chip set this also
    refuses the Default_Ignorable characters the review does not chip (Mongolian free variation
    selectors and the like), a presentation selector the review would let pass after a non-emoji
    base (``_presents_previous``), and anything unassigned in this Python's Unicode version.
    """
    for match in _NOT_PLAIN.finditer(text):
        i = match.start()
        ch = match.group()
        if ch == "\r" and text.startswith("\n", i + 1):
            continue
        if _is_hidden(ch, text[i - 1] if i else None, text[i + 1] if i + 1 < len(text) else None):
            return text.count("\n", 0, i) + 1, ord(ch)
    return None


def _clean_untrusted(value: str, field: str) -> str:
    # The parsed value, not the raw text: a YAML escape ("\ufe01") hides only here
    if (found := first_hidden(value)) is not None:
        raise SkillBundleError(f"SKILL.md {field} contains a hidden character (U+{found[1]:04X})")
    return value.strip()


def _check_parsed(meta: Any) -> None:
    """Every key and string value of the parsed frontmatter, at any depth: a YAML escape is
    ASCII in the reviewed file and hidden only once parsed, and agents read more keys than
    name and description (#233 review). Iterative, so nesting cannot exhaust the stack."""
    stack = [meta]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.keys())
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str) and (found := first_hidden(node)) is not None:
            raise SkillBundleError(
                f"SKILL.md frontmatter contains a hidden character (U+{found[1]:04X})"
            )


def parse_frontmatter(text: str, *, review: bool = False) -> tuple[str, str]:
    """``(name, description)`` from SKILL.md's YAML frontmatter, or ``SkillBundleError``."""
    lines = text.split("\n")
    if not lines or lines[0].rstrip("\r") != "---":
        raise SkillBundleError("SKILL.md must start with a YAML frontmatter block (---)")
    end = next((i for i, line in enumerate(lines[1:], 1) if line.rstrip("\r") == "---"), None)
    if end is None:
        raise SkillBundleError("SKILL.md frontmatter is not closed (---)")
    block = "\n".join(lines[1:end])
    if len(block.encode()) > MAX_FRONTMATTER_BYTES:
        raise SkillBundleError("SKILL.md frontmatter is too large")
    try:
        meta = yaml.load(block, Loader=_NoAliasLoader)  # noqa: S506 - safe loader subclass
    except (yaml.YAMLError, RecursionError):  # deep nesting recurses in the composer
        raise SkillBundleError("SKILL.md frontmatter is not valid YAML") from None
    if not isinstance(meta, dict):
        raise SkillBundleError("SKILL.md frontmatter must be a mapping")
    if review and _AGENT_CONFIG_KEYS & {str(k).lower() for k in meta}:
        raise SkillBundleError(
            "SKILL.md frontmatter may not set hooks, allowed-tools or model for an added skill"
        )
    if review:
        _check_parsed(meta)
    name, description = meta.get("name"), meta.get("description")
    if not isinstance(name, str) or len(name) > MAX_NAME_CHARS or not SKILL_NAME_RE.fullmatch(
        name
    ):
        raise SkillBundleError(
            "SKILL.md name must be 1-64 lowercase letters, digits and single hyphens"
        )
    if not isinstance(description, str) or not description.strip():
        raise SkillBundleError("SKILL.md description must not be empty")
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise SkillBundleError(f"SKILL.md description is over {MAX_DESCRIPTION_CHARS} characters")
    return name, _clean_untrusted(description, "description")


def _ignored(path: str) -> bool:
    """Dotfiles, ``.git``/``.github`` trees and macOS zip litter: skipped, never published."""
    return any(
        (p.startswith(".") and p not in {".", ".."}) or p == "__MACOSX"
        for p in path.split("/")
    )


def check_subdir(path: str) -> str:
    """A GitHub folder may sit under a dot folder (``.claude/skills/x``), never ``.git``."""
    parts = path.split("/")
    if (
        not path or len(path) > MAX_PATH_CHARS or "\\" in path or path.startswith("/")
        or len(parts) > MAX_DEPTH
        or not all(re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9._-]{0,127}", p) for p in parts)
        or any(p in {".", ".."} or p.lower() == ".git" for p in parts)
    ):
        raise SkillBundleError(f"unsafe path in bundle: {path[:80]!r}")
    return path


def check_path(path: str) -> str:
    if not path or len(path) > MAX_PATH_CHARS or "\\" in path or path.startswith("/"):
        raise SkillBundleError(f"unsafe path in bundle: {path[:80]!r}")
    parts = path.split("/")
    if len(parts) > MAX_DEPTH or not all(_PART_RE.fullmatch(p) for p in parts):
        raise SkillBundleError(f"unsafe path in bundle: {path[:80]!r}")
    if any(p.lower() == ".git" for p in parts):
        raise SkillBundleError(f"unsafe path in bundle: {path[:80]!r}")
    return path


def shown_text(data: bytes) -> str | None:
    """A file as the owner's review shows it: strict UTF-8 text, or None (an image, listed by
    name only). ``store.get_addition`` serves exactly these as text, and ``_check_content``
    text-checks exactly these, whatever their suffix (#233: a ``.gif`` can be valid UTF-8)."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _check_content(path: str, data: bytes, *, review: bool = True) -> None:
    suffix = Path(path).suffix.lower()
    text = shown_text(data)
    if suffix in _IMAGE_MAGIC:
        if not data.startswith(_IMAGE_MAGIC[suffix]):
            raise SkillBundleError(f"{path} is not a {suffix[1:]} image")
    elif text is None or "\0" in text:
        raise SkillBundleError(f"{path} is a binary file (only text and images are allowed)")
    if review and text is not None and (found := first_hidden(text)) is not None:
        # Hidden text could reach the agent unseen in the owner's review (Trojan Source).
        line, cp = found
        raise SkillBundleError(f"{path} contains a hidden character (U+{cp:04X} on line {line})")


def validate_bundle(
    files: dict[str, bytes], limits: BundleLimits = ADDED_LIMITS
) -> SkillBundle:
    """Validate ``files`` (paths relative to the skill root) and parse its SKILL.md."""
    if len(files) > MAX_FILES:
        raise SkillBundleError(f"a skill may have at most {MAX_FILES} files")
    seen: set[str] = set()
    total = 0
    for path, data in files.items():
        check_path(path)
        if path.lower() in seen:
            raise SkillBundleError(f"duplicate path in bundle: {path}")
        seen.add(path.lower())
        if len(data) > limits.max_file:
            raise SkillBundleError(f"{path} is over {limits.max_file // 1024} KiB")
        total += len(data)
        _check_content(path, data, review=limits.review)
    if total > limits.max_total:
        raise SkillBundleError(f"a skill may be at most {limits.max_total // 1024} KiB in all")
    if SKILL_MD not in files:
        raise SkillBundleError("the bundle has no SKILL.md at its root")
    if any(p.lower() == "skill.md" and p != SKILL_MD for p in files):
        raise SkillBundleError("SKILL.md must be named exactly SKILL.md")
    if len(files[SKILL_MD]) > limits.max_skill_md:
        raise SkillBundleError(f"SKILL.md is over {limits.max_skill_md // 1024} KiB")
    name, description = parse_frontmatter(files[SKILL_MD].decode("utf-8"), review=limits.review)
    return SkillBundle(name=name, description=description, files=dict(sorted(files.items())))


def _strip_single_root(files: dict[str, bytes]) -> dict[str, bytes]:
    """``myskill/SKILL.md`` (one top folder, as zips usually are) becomes ``SKILL.md``."""
    if SKILL_MD in files:
        return files
    tops = {p.split("/", 1)[0] for p in files}
    if len(tops) == 1 and all("/" in p for p in files):
        top = tops.pop()
        return {p[len(top) + 1 :]: d for p, d in files.items()}
    return files


def _read_capped(stream: IO[bytes], path: str) -> bytes:
    data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise SkillBundleError(f"{path} is over {MAX_FILE_BYTES // 1024} KiB")
    return data


def bundle_from_zip(data: bytes) -> SkillBundle:
    """A ``.zip`` upload, read in memory (never extracted)."""
    if len(data) > MAX_ARCHIVE_BYTES:
        raise SkillBundleError(f"the archive is over {MAX_ARCHIVE_BYTES // 1024} KiB")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError):
        raise SkillBundleError("the upload is not a valid zip archive") from None
    infos = zf.infolist()
    if len(infos) > MAX_FILES * 2:
        raise SkillBundleError(f"a skill may have at most {MAX_FILES} files")
    files: dict[str, bytes] = {}
    total = 0
    with zf:
        for info in infos:
            mode = info.external_attr >> 16
            kind = stat.S_IFMT(mode)
            if info.is_dir() or _ignored(info.filename):
                continue
            if kind == stat.S_IFLNK:
                raise SkillBundleError(f"{info.filename[:80]} is a symlink")
            if kind not in (0, stat.S_IFREG):
                raise SkillBundleError(f"{info.filename[:80]} is not a regular file")
            if mode & 0o111:
                raise SkillBundleError(f"{info.filename[:80]} is executable")
            if info.flag_bits & 0x1:
                raise SkillBundleError("encrypted zip entries are not supported")
            check_path(info.filename)
            if info.file_size > MAX_FILE_BYTES:
                raise SkillBundleError(f"{info.filename} is over {MAX_FILE_BYTES // 1024} KiB")
            try:
                with zf.open(info) as fh:
                    blob = _read_capped(fh, info.filename)
            except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError):
                raise SkillBundleError(f"{info.filename} could not be read") from None
            total += len(blob)
            if total > MAX_TOTAL_BYTES:
                raise SkillBundleError(
                    f"a skill may be at most {MAX_TOTAL_BYTES // 1024} KiB in all"
                )
            if info.filename in files:
                raise SkillBundleError(f"duplicate path in bundle: {info.filename[:80]}")
            files[info.filename] = blob
    return validate_bundle(_strip_single_root(files))


class _CountingReader(io.RawIOBase):
    """Raise once more than ``limit`` bytes have been read (a decompression-bomb fuse)."""

    def __init__(self, raw: IO[bytes], limit: int) -> None:
        self._raw = raw
        self._left = limit

    def readable(self) -> bool:
        return True

    def readinto(self, buf: Any) -> int:
        data = self._raw.read(min(len(buf), 64 * 1024))
        self._left -= len(data)
        if self._left < 0:
            raise SkillBundleError("the repository archive is too large")
        buf[: len(data)] = data
        return len(data)


def bundle_from_tarball(fh: IO[bytes], subdir: str = "") -> SkillBundle:
    """A GitHub ``tar.gz`` (one ``<repo>-<sha>/`` top folder), streamed, never extracted.

    Only members under ``subdir`` are kept; a symlink, hard link or special file there fails
    the bundle (elsewhere in the repo they are ignored, like every other file outside it).
    """
    prefix = f"{check_subdir(subdir)}/" if subdir else ""
    stream = _CountingReader(gzip.GzipFile(fileobj=fh), MAX_TARBALL_DECOMPRESSED_BYTES)
    files: dict[str, bytes] = {}
    total = 0
    members = 0
    try:
        with tarfile.open(fileobj=io.BufferedReader(stream), mode="r|") as tar:
            for member in tar:
                members += 1
                if members > MAX_TARBALL_MEMBERS:
                    raise SkillBundleError("the repository has too many files")
                parts = member.name.split("/", 1)
                rel = parts[1] if len(parts) == 2 else ""
                if not rel.startswith(prefix) or member.isdir() or rel == prefix:
                    continue
                inner = rel[len(prefix) :]
                if _ignored(inner):
                    continue
                if member.issym() or member.islnk():
                    raise SkillBundleError(f"{inner[:80]} is a link")
                if not member.isreg():
                    raise SkillBundleError(f"{inner[:80]} is not a regular file")
                if member.mode & 0o111:
                    raise SkillBundleError(f"{inner[:80]} is executable")
                check_path(inner)
                if len(files) >= MAX_FILES:
                    raise SkillBundleError(f"a skill may have at most {MAX_FILES} files")
                if member.size > MAX_FILE_BYTES:
                    raise SkillBundleError(f"{inner} is over {MAX_FILE_BYTES // 1024} KiB")
                extracted = tar.extractfile(member)
                blob = _read_capped(extracted, inner) if extracted is not None else b""
                total += len(blob)
                if total > MAX_TOTAL_BYTES:
                    raise SkillBundleError(
                        f"a skill may be at most {MAX_TOTAL_BYTES // 1024} KiB in all"
                    )
                files[inner] = blob
    except (tarfile.TarError, OSError, EOFError):
        raise SkillBundleError("the repository archive could not be read") from None
    if not files:
        raise SkillBundleError("no files found at that path in the repository")
    return validate_bundle(files)


def bundle_from_files(items: Iterable[tuple[str, bytes]]) -> SkillBundle:
    return validate_bundle(dict(items))


def bundle_from_directory(root: Path) -> SkillBundle:
    """A vendored skill folder (regular files only; a symlink or special file fails it)."""
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        rel = path.relative_to(root).as_posix()
        if not stat.S_ISREG(mode):
            raise SkillBundleError(f"{rel} is not a regular file")
        files[rel] = path.read_bytes()
    return validate_bundle(files, VENDORED_LIMITS)
