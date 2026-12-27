"""One commit of the partner's code as plain files, read-only and with no checkout (#371).

``source`` is a public GitHub repo (``str``) or a Git bundle the partner uploaded (``Path``).
Both are hostile input, so git runs in a killable child process with the limits of
``codaf.source_tree.child``: its own session, a minimal environment, an address-space limit and a
wall clock. On top of those, a file-size limit bounds the download (``fetch.unpackLimit=1`` keeps
everything received in one pack file), and only one protocol is allowed. Redirects are refused, so
a fetch never leaves github.com, and there is no way for git to ask for a credential.

Everything lives in one ``0700`` temporary folder that the parent makes and always deletes, so a
killed child leaves nothing behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import codaf
from codaf.github.public_repo import repo_slug
from codaf.source_tree.child import (
    CHILD_ADDRESS_SPACE_BYTES,
    MAX_RESULT_BYTES,
    _kill_group,
    child_env,
)
from codaf.source_tree.tree import (
    EvidenceTreeError,
    HeadTree,
    TreeLimits,
    _git,
    _write_commit_tree,
)

MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 180.0
_SHA = re.compile(r"[0-9a-f]{40}")
_REF = re.compile(r"HEAD|refs/[A-Za-z0-9._/-]+")
_BUNDLE_SIGNATURES = (b"# v2 git bundle\n", b"# v3 git bundle\n")
_GIT_CONFIG = (
    "protocol.allow=never",
    "http.followRedirects=false",
    "credential.helper=",
    "core.fsmonitor=false",
    "transfer.bundleURI=false",
    "fetch.recurseSubmodules=false",
    "fetch.unpackLimit=1",
    "gc.auto=0",
    "maintenance.auto=false",
    "pack.threads=1",
)


PROBLEMS = {
    "not_public_github": "Only public github.com repos can be read.",
    "not_a_bundle": "The file is not a Git bundle.",
    "bad_commit": "The commit must be a full 40-character sha.",
    "too_large": "The code is damaged, or larger than a review can download.",
    "too_many_files": "The commit has too many files to list.",
    "timed_out": "Reading the commit took too long.",
    "private_or_missing": "The repo is private or does not exist.",
    "commit_not_found": "The source does not hold that commit.",
    "no_head": "The source has no HEAD. Name a commit, or add HEAD to the bundle.",
    "incomplete_bundle": "The bundle needs commits it does not hold. Bundle the full history.",
    "unreadable": "Git could not read the source.",
}
# What git (or the tree code) says, to our own code. Its words can quote a ref name, a server's
# message or a path, so they never leave the child process.
_GIT_SAYS = (
    ("could not read Username", "private_or_missing"),
    ("Authentication failed", "private_or_missing"),
    ("not our ref", "commit_not_found"),
    ("prerequisite commits", "incomplete_bundle"),
    ("tree entries", "too_many_files"),
    ("file list is larger", "too_many_files"),
)


class RepoSourceError(RuntimeError):
    """The commit could not be read: ``code`` is a key of ``PROBLEMS``, the message its text."""

    def __init__(self, code: str) -> None:
        self.code = code if code in PROBLEMS else "unreadable"
        super().__init__(PROBLEMS[self.code])


def _remote(source: str | Path) -> str:
    """What git is given: a github.com URL the app builds, or a checked bundle's full path."""
    if isinstance(source, str):
        try:
            return f"https://github.com/{repo_slug(source)}.git"
        except ValueError:
            raise RepoSourceError("not_public_github") from None
    path = source.resolve()
    # Git also accepts a repo folder, or a file that points at one, and would then obey that
    # repo's own config. So only a real bundle file gets through.
    if not path.is_file():
        raise RepoSourceError("not_a_bundle")
    if path.stat().st_size > MAX_DOWNLOAD_BYTES:
        raise RepoSourceError("too_large")
    with path.open("rb") as fh:
        if fh.read(len(_BUNDLE_SIGNATURES[0])) not in _BUNDLE_SIGNATURES:
            raise RepoSourceError("not_a_bundle")
    return str(path)


async def resolve_head(source: str | Path, *, timeout: float = FETCH_TIMEOUT_SECONDS) -> str:
    """The full sha of the repo's default-branch head, or of the bundle's ``HEAD``."""
    remote = _remote(source)
    work = Path(tempfile.mkdtemp(prefix="codaf_review_"))
    try:
        return str((await _run_child(work, remote, None, TreeLimits(), timeout))["head_sha"])
    finally:
        shutil.rmtree(work, ignore_errors=True)


@contextlib.asynccontextmanager
async def commit_tree(
    source: str | Path,
    commit: str,
    *,
    limits: TreeLimits | None = None,
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> AsyncIterator[HeadTree]:
    """``commit``'s regular files, for as long as the block runs; deleted however it ends."""
    if not _SHA.fullmatch(commit):
        raise RepoSourceError("bad_commit")
    remote = _remote(source)
    own = replace(limits or TreeLimits(), nested_vendored=True)
    work = Path(tempfile.mkdtemp(prefix="codaf_review_"))
    try:
        fields = await _run_child(work, remote, commit, own, timeout)
        fields["skipped"] = tuple((path, reason) for path, reason in fields["skipped"])
        fields["unread_source"] = tuple(fields["unread_source"])
        fields["unread_data"] = tuple(fields["unread_data"])
        fields["vendored"] = tuple((folder, files) for folder, files in fields["vendored"])
        yield HeadTree(**{**fields, "root": work / "tree"})
    finally:
        shutil.rmtree(work, ignore_errors=True)


async def _run_child(
    work: Path, remote: str, commit: str | None, limits: TreeLimits, timeout: float
) -> dict[str, Any]:
    backend = str(Path(codaf.__file__).resolve().parents[1])
    code = (
        f"import sys; sys.path.insert(0, {backend!r}); "
        "from codaf.validation.repo_source import main; raise SystemExit(main())"
    )
    git_dir = work / "git"
    git_dir.mkdir(mode=0o700)
    spec = {
        "git_dir": str(git_dir), "dest": str(work / "tree"), "remote": remote, "commit": commit,
        "limits": {**asdict(limits), "git_timeout_seconds": timeout},
        "max_download_bytes": MAX_DOWNLOAD_BYTES,
    }
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-c", code,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=child_env(), cwd=git_dir, start_new_session=True,
    )
    try:
        async with asyncio.timeout(timeout):  # not wait_for: it can drop a cancel
            out, err = await proc.communicate(json.dumps(spec).encode())
    except TimeoutError:
        raise RepoSourceError("timed_out") from None
    finally:
        _kill_group(proc.pid)  # also a helper of git's that outlived it
        if proc.returncode is None:
            with contextlib.suppress(Exception):
                await asyncio.shield(asyncio.wait_for(proc.wait(), timeout=5))
        shutil.rmtree(git_dir, ignore_errors=True)
    if proc.returncode != 0:
        raise RepoSourceError(err.decode(errors="replace").strip())  # one code, or "unreadable"
    if len(out) > MAX_RESULT_BYTES:
        raise RepoSourceError("too_many_files")
    return dict(json.loads(out))


# --- the child --------------------------------------------------------------------------------


def _read(spec: dict[str, Any]) -> dict[str, Any]:
    home, dest, remote = Path(spec["git_dir"]), Path(spec["dest"]), str(spec["remote"])
    limits = TreeLimits(**spec["limits"])
    bare = home / "repo.git"
    # ``remote`` comes from ``_remote``, so its scheme is https, or none for a bundle's path.
    scheme = urlsplit(remote).scheme or "file"
    config = (*_GIT_CONFIG, f"protocol.{scheme}.allow=always")

    def git(*args: str) -> str:
        out = _git(bare if bare.exists() else home, home, *args, config=config,
                   timeout=limits.git_timeout_seconds)
        return out.decode("utf-8", "replace")

    git("init", "--bare", "--quiet", "--object-format=sha1", str(bare))
    commit = spec["commit"]
    is_bundle = scheme == "file"
    refs: dict[str, str] = {}
    if is_bundle or commit is None:
        listed = git("ls-remote", "--", remote, *([] if is_bundle else ["HEAD"]))
        refs = {
            name: sha for sha, _, name in (line.partition("\t") for line in listed.split("\n"))
            if _REF.fullmatch(name) and _SHA.fullmatch(sha)
        }
    if commit is None:
        if "HEAD" not in refs:
            raise RepoSourceError("no_head")
        return {"head_sha": refs["HEAD"]}
    if is_bundle:  # one pack holds every commit of the bundle, whichever ref is asked for
        if not refs:
            raise RepoSourceError("commit_not_found")
        git("fetch", "--quiet", "--no-tags", "--", remote, next(iter(refs)))
    else:
        git("fetch", "--quiet", "--no-tags", "--depth=1", "--", remote, commit)
    try:
        found = git("rev-parse", "--verify", f"{commit}^{{commit}}").strip()
    except EvidenceTreeError:
        found = ""
    if found != commit:
        raise RepoSourceError("commit_not_found")
    dest.mkdir(mode=0o700)
    fields = asdict(_write_commit_tree(bare, home, commit, dest, limits))
    del fields["root"]
    return fields


def _code_for(exc: Exception) -> str:
    if isinstance(exc, RepoSourceError):
        return exc.code
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timed_out"
    text = str(exc)
    for said, code in _GIT_SAYS:
        if said in text:
            return code
    # The size limit kills git's index-pack; what git then says depends on its version.
    if text.endswith("git fetch failed: ") or "index-pack" in text:
        return "too_large"
    return "unreadable"


def main() -> int:
    import resource

    spec = json.loads(sys.stdin.read())
    space, size = CHILD_ADDRESS_SPACE_BYTES, spec["max_download_bytes"]
    resource.setrlimit(resource.RLIMIT_AS, (space, space))  # both inherited by git
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
    try:
        fields = _read(spec)
    except Exception as exc:  # noqa: BLE001 - one code for the parent, never the words
        print(_code_for(exc), file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(fields))
    return 0
