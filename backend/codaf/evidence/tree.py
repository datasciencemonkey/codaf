"""Rebuild a run's head tree from its downloaded bundle, as hostile input (issue #181).

``validate_pwaf`` and the User-Agent proof read files from a directory. The repo content is
untrusted (the agent wrote the bundle; the base came from a public repo), so the app never checks
it out. Instead, in a private quarantine:

1. The bundle's sha256 must equal ``result.json``'s ``bundle_sha256`` (the publisher already
   checked it; checked again because this is a separate read).
2. ``git clone --bare`` of the local origin mirror, then ``git fetch`` of the bundle's branch,
   with the same hardened git as ``BundleChecker`` (no global or system config, temp ``HOME``,
   ``core.hooksPath=/dev/null``, fsck on every object). The head must descend from ``base_sha``.
3. ``git ls-tree -r -z --long`` lists the head tree; only blobs of mode ``100644``/``100755``
   with a safe path are read (``git cat-file --batch``) and written into a fresh ``0700``
   directory with ``O_CREAT|O_EXCL|O_NOFOLLOW`` (``0600``). Symlinks, submodules, oversized
   files, ``.git`` paths and the directories ``validate_pwaf`` ignores are skipped and listed.

There is no checkout, so no smudge filters, hooks, LFS or ``.gitattributes`` ever run, and the
result holds only regular files and directories the app created.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

# The directories the vendored validate_pwaf skips (validator.py ``_EXCLUDE_DIRS``).
EXCLUDED_DIRS = frozenset(
    {"node_modules", "target", "__pycache__", ".git", "vendor", "dist", "build", ".gradle"}
)
_FILE_MODES = frozenset({"100644", "100755"})
_MAX_PATH_BYTES = 1024
_MAX_PART_BYTES = 255
_MAX_SKIPPED_LISTED = 50
# Skips validate_pwaf would not have read either (it ignores these dirs), or whose content is not
# a file of the commit (a symlink's target, a submodule's commit). Every other skip (size, cap,
# unsafe or undecodable name, odd mode) is a file it would have read: the pack fails closed.
_NOT_READ_BY_VALIDATOR = frozenset({"excluded directory", "symlink", "submodule"})


# Which left-out paths could hold code a reviewer would need (``HeadTree.unread_source``).
_SOURCE_SUFFIXES = frozenset(
    ".bash .bat .c .cc .cjs .clj .cpp .cs .css .cxx .dart .ex .exs .go .gradle .groovy .h .hpp "
    ".hs .htm .html .ipynb .java .jl .js .jsx .kt .kts .lua .m .mjs .mm .php .pl .ps1 .py .pyi "
    ".pyx .r .rb .rs .scala .sh .sql .svelte .swift .tf .ts .tsx .vb .vue .zsh".split()
)
_SOURCE_NAMES = frozenset({"dockerfile", "jenkinsfile", "makefile", "rakefile"})
_BUILD_DIRS = frozenset({"dist", "build"})
_MEDIA_SUFFIXES = frozenset(
    ".avif .bmp .eot .gif .ico .jpeg .jpg .mov .mp3 .mp4 .otf .pdf .png .svg .ttf .wav .webm "
    ".webp .woff .woff2".split()
)


class EvidenceTreeError(RuntimeError):
    """The bundle could not be turned into a tree; no evidence is built for the run."""


@dataclass(frozen=True, slots=True)
class TreeLimits:
    max_files: int = 5000
    max_file_bytes: int = 1024 * 1024
    max_total_bytes: int = 32 * 1024 * 1024
    # Every ls-tree entry is parsed (and skipped ones counted), so a tree with millions of tiny
    # entries is refused before parsing.
    max_entries: int = 50_000
    # A tiny repo can name thousands of files each under its own 500-deep chain of directories.
    max_dirs: int = 20_000
    git_timeout_seconds: float = 30.0


@dataclass(frozen=True, slots=True)
class HeadTree:
    """``root`` holds the head commit's regular files; ``skipped`` lists what was left out."""

    head_sha: str
    root: Path
    files: int
    total_bytes: int
    skipped: tuple[tuple[str, str], ...]
    skipped_total: int
    truncated: bool
    # Files left out that validate_pwaf would have read (over a cap, an unsafe or undecodable
    # name, an odd mode): the result cannot speak for the whole commit, so the pack fails closed
    # (``codaf.evidence.pack``).
    incomplete: int = 0
    # Every left-out path that may be code: by name, any submodule, and everything but media in
    # ``dist/`` or ``build/``. Unlike ``skipped``, never shortened (``codaf.validation``).
    unread_source: tuple[str, ...] = ()


def _git(
    cwd: Path, home: Path, *args: str, timeout: float, stdin: bytes | None = None,
    config: tuple[str, ...] = (),
) -> bytes:
    """One hardened git call. ``config``: extra ``-c`` settings (``codaf.validation``)."""
    git_bin = shutil.which("git") or "/usr/bin/git"
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [git_bin, "-c", "transfer.fsckObjects=true", "-c", "fetch.fsckObjects=true",
         "-c", "core.hooksPath=/dev/null", *(a for c in config for a in ("-c", c)), *args],
        cwd=cwd, env=env, input=stdin, capture_output=True, check=False, timeout=timeout,
    )
    if proc.returncode != 0:
        first = proc.stderr.decode(errors="replace").strip().splitlines()[:1]
        raise EvidenceTreeError(f"git {args[0]} failed: {' '.join(first)[:200]}")
    return proc.stdout


def _skip_reason(path: str, mode: str, size: int, limits: TreeLimits) -> str | None:
    parts = path.split("/")
    if mode == "120000":
        return "symlink"
    if mode == "160000":
        return "submodule"
    if mode not in _FILE_MODES:
        return "not a regular file"
    if (
        len(path.encode()) > _MAX_PATH_BYTES
        or any(p in {"", ".", ".."} or len(p.encode()) > _MAX_PART_BYTES for p in parts)
        or any(p.lower() == ".git" for p in parts)
    ):
        return "unsafe path"
    if any(p in EXCLUDED_DIRS for p in parts[:-1]):
        return "excluded directory"
    if size > limits.max_file_bytes:
        return f"larger than {limits.max_file_bytes} bytes"
    return None


def may_be_source(path: str) -> bool:
    """Whether ``path`` names code, or anything but media in ``dist/`` or ``build/``."""
    *dirs, name = path.lower().split("/")
    suffix = os.path.splitext(name)[1]
    return (
        suffix in _SOURCE_SUFFIXES
        or name in _SOURCE_NAMES
        or (suffix not in _MEDIA_SUFFIXES and not _BUILD_DIRS.isdisjoint(dirs))
    )


def _new_dirs(path: str, seen: set[str]) -> list[str]:
    """The directories ``path`` needs that ``seen`` does not hold yet."""
    out: list[str] = []
    cut = path.rfind("/")
    while cut > 0 and path[:cut] not in seen:
        out.append(path[:cut])
        cut = path.rfind("/", 0, cut)
    return out


def _parse_ls_tree(raw: bytes) -> list[tuple[str, str, str, int, str]]:
    """``(mode, type, sha, size, path)`` per entry of ``ls-tree -r -z --long``."""
    out: list[tuple[str, str, str, int, str]] = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        meta, _, path = entry.partition(b"\t")
        mode, kind, sha, size = meta.decode().split()
        try:
            path_s = path.decode("utf-8")
        except UnicodeDecodeError:
            path_s = path.decode("utf-8", errors="replace")
            kind = "undecodable"
        out.append((mode, kind, sha, int(size) if size.isdigit() else -1, path_s))
    return out


def _read_blobs(bare: Path, home: Path, shas: list[str], timeout: float) -> dict[str, bytes]:
    if not shas:
        return {}
    raw = _git(bare, home, "cat-file", "--batch", timeout=timeout,
               stdin=("\n".join(shas) + "\n").encode())
    blobs: dict[str, bytes] = {}
    pos = 0
    for sha in shas:
        nl = raw.index(b"\n", pos)
        header = raw[pos:nl].decode().split()
        if len(header) != 3 or header[0] != sha or header[1] != "blob":
            raise EvidenceTreeError("unexpected git cat-file output")
        size = int(header[2])
        start = nl + 1
        blobs[sha] = raw[start : start + size]
        pos = start + size + 1
    return blobs


def _write_file(root: Path, rel: str, data: bytes) -> None:
    parent = root
    for part in rel.split("/")[:-1]:
        parent = parent / part
        try:
            parent.mkdir(mode=0o700)
        except FileExistsError:
            if parent.is_symlink() or not parent.is_dir():
                raise EvidenceTreeError(f"path clash at {rel!r}") from None
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(parent / rel.rsplit("/", 1)[-1], flags, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _write_commit_tree(
    bare: Path, home: Path, commit: str, dest: Path, cfg: TreeLimits
) -> HeadTree:
    """Write ``commit``'s regular files into the empty directory ``dest``. No checkout, and no
    base or branch: the caller decides which commit, and removes ``dest`` on failure."""
    timeout = cfg.git_timeout_seconds
    listing = _git(bare, home, "ls-tree", "-r", "-z", "--long", "--full-tree", commit,
                   timeout=timeout)
    if listing.count(b"\0") > cfg.max_entries:
        raise EvidenceTreeError(f"the commit has more than {cfg.max_entries} tree entries")
    entries = _parse_ls_tree(listing)
    del listing
    skipped: list[tuple[str, str]] = []
    skipped_total = 0
    incomplete = 0
    chosen: list[tuple[str, str, int]] = []
    total = 0
    truncated = False
    dirs: set[str] = set()
    unread_source: list[str] = []
    for mode, kind, sha, size, path in sorted(entries, key=lambda e: e[4]):
        reason = "unreadable name" if kind == "undecodable" else _skip_reason(
            path, mode, size, cfg
        )
        if reason is None and kind != "blob":
            reason = "not a regular file"
        new_dirs = _new_dirs(path, dirs) if reason is None else []
        if reason is None and (
            len(chosen) >= cfg.max_files
            or total + size > cfg.max_total_bytes
            or len(dirs) + len(new_dirs) > cfg.max_dirs
        ):
            truncated = True
            reason = "over the evidence tree cap"
        if reason is not None:
            skipped_total += 1
            if reason not in _NOT_READ_BY_VALIDATOR:
                incomplete += 1
            if len(skipped) < _MAX_SKIPPED_LISTED:
                skipped.append((path, reason))
            if mode == "160000" or may_be_source(path):
                unread_source.append(path)
            continue
        dirs.update(new_dirs)
        chosen.append((path, sha, size))
        total += size
    blobs = _read_blobs(bare, home, [sha for _, sha, _ in chosen], timeout)
    for path, sha, _ in chosen:
        _write_file(dest, path, blobs[sha])
    return HeadTree(
        head_sha=commit,
        root=dest,
        files=len(chosen),
        total_bytes=total,
        skipped=tuple(skipped),
        skipped_total=skipped_total,
        truncated=truncated,
        incomplete=incomplete,
        unread_source=tuple(unread_source),
    )


def materialize_head_tree(
    *,
    origin_bare_path: Path,
    bundle_path: Path,
    expected_bundle_sha256: str,
    base_sha: str,
    branch: str,
    dest: Path,
    limits: TreeLimits | None = None,
) -> HeadTree:
    """Write the bundle head's regular files into ``dest`` (which must not exist yet)."""
    cfg = limits or TreeLimits()
    if hashlib.sha256(bundle_path.read_bytes()).hexdigest() != expected_bundle_sha256.lower():
        raise EvidenceTreeError("bundle sha256 does not match result.json")
    if dest.exists() or dest.is_symlink():
        raise EvidenceTreeError(f"evidence tree destination already exists: {dest}")
    dest.mkdir(mode=0o700)
    quarantine = Path(tempfile.mkdtemp(prefix="codaf_evidence_"))
    try:
        home = quarantine / "home"
        home.mkdir(mode=0o700)
        bare = quarantine / "repo.git"
        timeout = cfg.git_timeout_seconds
        _git(quarantine, home, "clone", "--bare", "--quiet", str(origin_bare_path), str(bare),
             timeout=timeout)
        _git(bare, home, "fetch", "--quiet", str(bundle_path),
             f"refs/heads/{branch}:refs/evidence/head", timeout=timeout)
        head = _git(bare, home, "rev-parse", "refs/evidence/head^{commit}",
                    timeout=timeout).decode().strip()
        _git(bare, home, "merge-base", "--is-ancestor", base_sha, head, timeout=timeout)
        return _write_commit_tree(bare, home, head, dest, cfg)
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise EvidenceTreeError(f"git timed out after {exc.timeout} s") from None
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(quarantine, ignore_errors=True)
