"""One commit of the partner's code as plain files, read-only and with no checkout (#371).

``source`` is a public GitHub repo (``str``) or a Git bundle the partner uploaded (``Path``).
Both are hostile input, so git runs in a killable child process with the limits of
``codaf.evidence.runner``: its own session, a minimal environment, an address-space limit and a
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
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import codaf
from codaf.evidence.runner import (
    CHILD_ADDRESS_SPACE_BYTES,
    MAX_RESULT_BYTES,
    _kill_group,
    child_env,
)
from codaf.evidence.tree import EvidenceTreeError, HeadTree, TreeLimits, _git, _write_commit_tree
from codaf.github.public_repo import repo_slug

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


class RepoSourceError(RuntimeError):
    """The commit could not be read. The message holds no credential (there is none)."""


def _remote(source: str | Path) -> str:
    """What git is given: a github.com URL the app builds, or a checked bundle's full path."""
    if isinstance(source, str):
        try:
            return f"https://github.com/{repo_slug(source)}.git"
        except ValueError as exc:
            raise RepoSourceError(str(exc)) from None
    path = source.resolve()
    # Git also accepts a repo folder, or a file that points at one, and would then obey that
    # repo's own config. So only a real bundle file gets through.
    if not path.is_file():
        raise RepoSourceError("the Git bundle is not a file")
    if path.stat().st_size > MAX_DOWNLOAD_BYTES:
        raise RepoSourceError(f"the Git bundle is larger than {MAX_DOWNLOAD_BYTES} bytes")
    with path.open("rb") as fh:
        if fh.read(len(_BUNDLE_SIGNATURES[0])) not in _BUNDLE_SIGNATURES:
            raise RepoSourceError("the file is not a Git bundle")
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
        raise RepoSourceError("the commit must be a full 40-character sha")
    remote = _remote(source)
    work = Path(tempfile.mkdtemp(prefix="codaf_review_"))
    try:
        fields = await _run_child(work, remote, commit, limits or TreeLimits(), timeout)
        fields["skipped"] = tuple((path, reason) for path, reason in fields["skipped"])
        fields["unread_source"] = tuple(fields["unread_source"])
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
        out, err = await asyncio.wait_for(
            proc.communicate(json.dumps(spec).encode()), timeout=timeout
        )
    except TimeoutError:
        raise RepoSourceError(f"reading the commit timed out after {timeout:.0f} s") from None
    finally:
        _kill_group(proc.pid)  # also a helper of git's that outlived it
        if proc.returncode is None:
            with contextlib.suppress(Exception):
                await asyncio.shield(asyncio.wait_for(proc.wait(), timeout=5))
        shutil.rmtree(git_dir, ignore_errors=True)
    if proc.returncode != 0:
        detail = err.decode(errors="replace").strip().splitlines()[-1:] or ["no output"]
        raise RepoSourceError(detail[0][:300])
    if len(out) > MAX_RESULT_BYTES:
        raise RepoSourceError("the commit has too many files to list")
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
            raise EvidenceTreeError("the source has no HEAD: name a commit, or bundle HEAD too")
        return {"head_sha": refs["HEAD"]}
    if is_bundle:  # one pack holds every commit of the bundle, whichever ref is asked for
        if not refs:
            raise EvidenceTreeError("the Git bundle holds no branch")
        git("fetch", "--quiet", "--no-tags", "--", remote, next(iter(refs)))
    else:
        git("fetch", "--quiet", "--no-tags", "--depth=1", "--", remote, commit)
    if git("rev-parse", "--verify", f"{commit}^{{commit}}").strip() != commit:
        raise EvidenceTreeError("the source does not hold that commit")
    dest.mkdir(mode=0o700)
    fields = asdict(_write_commit_tree(bare, home, commit, dest, limits))
    del fields["root"]
    return fields


def main() -> int:
    import resource

    spec = json.loads(sys.stdin.read())
    space, size = CHILD_ADDRESS_SPACE_BYTES, spec["max_download_bytes"]
    resource.setrlimit(resource.RLIMIT_AS, (space, space))  # both inherited by git
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
    try:
        fields = _read(spec)
    except subprocess.TimeoutExpired:
        print("reading the commit timed out", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - one line for the parent
        text = str(exc)
        if "could not read Username" in text or "Authentication failed" in text:
            text = "the repo is private or does not exist"
        elif text.endswith("failed: ") or "index-pack" in text:
            # The size limit kills git's index-pack; what git then says depends on its version.
            text = f"the download is damaged, or larger than the {size} bytes allowed"
        print(" ".join(text.split())[:300] or type(exc).__name__, file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(fields))
    return 0
