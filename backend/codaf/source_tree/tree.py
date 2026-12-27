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

import bisect
import hashlib
import os
import posixpath
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

# The directories the vendored validate_pwaf skips (validator.py ``_EXCLUDE_DIRS``).
EXCLUDED_DIRS = frozenset(
    {"node_modules", "target", "__pycache__", ".git", "vendor", "dist", "build", ".gradle"}
)
LFS_POINTER_HEADER = b"version https://git-lfs.github.com/spec/v1"
_FILE_MODES = frozenset({"100644", "100755"})
_MAX_PATH_BYTES = 1024
_MAX_PART_BYTES = 255
_MAX_SKIPPED_LISTED = 50
# Skips validate_pwaf would not have read either (it ignores these dirs), or whose content is not
# a file of the commit (a symlink's target, a submodule's commit). Every other skip (size, cap,
# unsafe or undecodable name, odd mode) is a file it would have read: the pack fails closed.
_NOT_READ_BY_VALIDATOR = frozenset({"excluded directory", "symlink", "submodule"})


# At the root of the commit, these hold someone else's code: listed for the reader
# (``HeadTree.vendored``), but it does not stop an answer. Deeper down the name proves nothing
# (``src/vendor/`` may be about vendors, or hide code), so files there count like any other. The
# other excluded dirs hold build output, which is the product's own.
_VENDORED_DIRS = frozenset({"node_modules", "vendor"})
# What an unread file is, by name (``unread_kind``). Media and documents are only counted. Archives
# and data are always named for the reader, but ordinary repos hold them (a Gradle wrapper, a zip
# fixture), so they do not stop an answer. Everything else does: a kind of file nobody thought of
# blocks an answer instead of slipping past it.
_MEDIA_SUFFIXES = frozenset(
    ".avif .bmp .gif .heic .ico .jpeg .jpg .png .svg .tif .tiff .webp "  # images
    ".eot .otf .ttf .woff .woff2 "  # fonts
    ".aac .flac .m4a .mov .mp3 .mp4 .ogg .wav .webm "  # audio and video
    ".pdf .doc .docx .odp .ods .odt .ppt .pptx .xls .xlsx".split()  # documents (no macro formats)
)
_DATA_SUFFIXES = frozenset(
    ".7z .aar .bz2 .ear .gz .jar .rar .tar .tbz2 .tgz .txz .war .whl .xz .zip .zst "  # archives
    ".avro .bin .csv .dat .db .feather .geojson .json .jsonl .ndjson .npy .npz .orc .parquet "
    ".pickle .pkl .sqlite .sqlite3 .tsv "  # data
    ".jks .keystore .p12 .pfx".split()  # keystores
)
_DATA_NAMES = frozenset(
    {
        ".ds_store", "thumbs.db", "bun.lock", "bun.lockb", "cargo.lock", "composer.lock",
        "gemfile.lock", "go.sum", "npm-shrinkwrap.json", "package-lock.json", "pipfile.lock",
        "pnpm-lock.yaml", "poetry.lock", "uv.lock", "yarn.lock",
    }
)
_BUILD_DIRS = EXCLUDED_DIRS - _VENDORED_DIRS
_MAX_LISTING_BYTES = 64 * 1024 * 1024
_MAX_LINK_BYTES = 1024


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
    # Also write ``vendor/`` and ``node_modules/`` folders that are not at the root. validate_pwaf
    # skips them at any depth, so evidence packs do not; the code reviewer does.
    nested_vendored: bool = False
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
    # Every left-out path that may hold code (``unread_kind``), any submodule, and any symlink
    # that leaves the commit; then every left-out archive or data file. Unlike ``skipped``, never
    # shortened (``codaf.validation``).
    unread_source: tuple[str, ...] = ()
    unread_data: tuple[str, ...] = ()
    # Each vendored folder at the root (all of it is left out), with its number of files.
    vendored: tuple[tuple[str, int], ...] = ()


def _git_command(home: Path, *args: str) -> tuple[list[str], dict[str, str]]:
    git_bin = shutil.which("git") or "/usr/bin/git"
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    argv = [
        git_bin, "-c", "transfer.fsckObjects=true", "-c", "fetch.fsckObjects=true",
        "-c", "core.hooksPath=/dev/null", *args,
    ]
    return argv, env


def _git(
    cwd: Path, home: Path, *args: str, timeout: float, stdin: bytes | None = None,
    config: tuple[str, ...] = (),
) -> bytes:
    """One hardened git call. ``config``: extra ``-c`` settings (``codaf.validation``)."""
    argv, env = _git_command(home, *(a for c in config for a in ("-c", c)), *args)
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        argv, cwd=cwd, env=env, input=stdin, capture_output=True, check=False, timeout=timeout,
    )
    if proc.returncode != 0:
        first = proc.stderr.decode(errors="replace").strip().splitlines()[:1]
        raise EvidenceTreeError(f"git {args[0]} failed: {' '.join(first)[:200]}")
    return proc.stdout


def _list_tree(bare: Path, home: Path, commit: str, cfg: TreeLimits) -> bytes:
    """``git ls-tree`` of the whole commit, stopped at the entry limit: a few small objects can
    list millions of files, so the output is never collected first and counted after."""
    argv, env = _git_command(home, "ls-tree", "-r", "-z", "--long", "--full-tree", commit)
    listing = bytearray()
    entries = 0
    late = threading.Event()
    with subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        argv, cwd=bare, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        def expire() -> None:
            late.set()
            proc.kill()

        timer = threading.Timer(cfg.git_timeout_seconds, expire)
        timer.start()
        try:
            assert proc.stdout is not None
            while chunk := proc.stdout.read1(65536):
                listing += chunk
                entries += chunk.count(b"\0")
                if entries > cfg.max_entries or len(listing) > _MAX_LISTING_BYTES:
                    proc.kill()
                    raise EvidenceTreeError(
                        f"the commit has more than {cfg.max_entries} tree entries"
                        if entries > cfg.max_entries
                        else f"the commit's file list is larger than {_MAX_LISTING_BYTES} bytes"
                    )
            proc.wait()  # still under the timer
        finally:
            timer.cancel()
    if late.is_set():
        raise subprocess.TimeoutExpired(argv, cfg.git_timeout_seconds)
    if proc.returncode != 0:
        raise EvidenceTreeError("git ls-tree failed")
    return bytes(listing)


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
    skipped_below = _BUILD_DIRS if limits.nested_vendored else EXCLUDED_DIRS
    if len(parts) > 1 and (
        parts[0] in EXCLUDED_DIRS or not skipped_below.isdisjoint(parts[1:-1])
    ):
        return "excluded directory"
    if size > limits.max_file_bytes:
        return f"larger than {limits.max_file_bytes} bytes"
    return None


def unread_kind(path: str) -> Literal["code", "data", "media"]:
    """What an unread ``path`` may be: code, unless its name says otherwise. An archive in a build
    folder is the built product, so that is code too."""
    *dirs, name = path.split("/")
    name = name.lower()
    suffix = os.path.splitext(name)[1]
    if suffix in _MEDIA_SUFFIXES:
        return "media"
    if name in _DATA_NAMES or (suffix in _DATA_SUFFIXES and _BUILD_DIRS.isdisjoint(dirs)):
        return "data"
    return "code"


def _links_inside(links: dict[str, bytes], paths: list[str]) -> set[str]:
    """The symlinks that only name another entry of the commit, which is judged by itself (but
    ``run.sh -> logo.png`` is not let off: the link says code, the target says image).
    ``paths`` is sorted, so a folder is found by the first path under it."""
    inside = set()
    for link, target in links.items():
        text = target.decode("utf-8", "replace")
        full = posixpath.normpath(posixpath.join(posixpath.dirname(link), text))
        at = [bisect.bisect_left(paths, p) for p in (full, f"{full}/")]
        says_code = unread_kind(full) == "code" or unread_kind(link) != "code"
        if says_code and not text.startswith("/") and (
            paths[at[0] : at[0] + 1] == [full]
            or any(p.startswith(f"{full}/") for p in paths[at[1] : at[1] + 1])
        ):
            inside.add(link)
    return inside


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
    entries = _parse_ls_tree(_list_tree(bare, home, commit, cfg))
    skipped: list[tuple[str, str]] = []
    skipped_total = 0
    incomplete = 0
    chosen: list[tuple[str, str, int]] = []
    total = 0
    truncated = False
    dirs: set[str] = set()
    unread: dict[str, list[str]] = {"code": [], "data": [], "media": []}
    vendored: dict[str, int] = {}
    links: dict[str, str] = {}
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
            folder, below, _ = path.partition("/")
            if below and folder in _VENDORED_DIRS and mode != "160000":
                vendored[folder] = vendored.get(folder, 0) + 1
            elif mode == "120000" and kind == "blob" and size <= _MAX_LINK_BYTES:
                links[path] = sha
            else:
                kind_of = "code" if mode in {"120000", "160000"} else unread_kind(path)
                unread[kind_of].append(path)
            continue
        dirs.update(new_dirs)
        chosen.append((path, sha, size))
        total += size
    targets = _read_blobs(bare, home, list(links.values()), timeout)
    inside = _links_inside(
        {p: targets[sha] for p, sha in links.items()}, sorted(e[4] for e in entries)
    )
    unread_source = sorted({*unread["code"], *links} - inside)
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
        unread_data=tuple(unread["data"]),
        vendored=tuple(sorted(vendored.items())),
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
