"""The ``publisher`` component slot (#145, PartyFact spec §7.5, §8, §14 step 6).

``register_components`` fills the #137 ``publisher`` slot with a ``RunPublisher``: when a
Sandbox run ends with ``result.json`` + ``result.bundle``, the worker hands the bundle here and
gets back one of

* ``in_review``: ``BundleChecker`` passed and the PR was opened **in-process** through the Git
  Data API with the in-memory ``GitHubTokenVault`` token (invariant 1);
* ``no_changes``: the run committed nothing above ``base_sha``;
* ``needs_human`` with a plain reason (policy rejection, GitHub not connected, API error, origin
  unreachable). A configured install never ends a run as "not configured".

``BundleChecker`` needs a local bare repo that holds ``base_sha``. v1 runs are public repos
only (§19), so ``OriginRepoCache`` keeps a credential-free bare mirror of the public GitHub
repo: hardened git (no global/system config, temp ``HOME``, no credential helper, hooks off,
fsck on, **https only**), never a token. The same cache pins ``base_sha`` at dispatch
(``resolve_base_sha``): an approved run is queued with ``base_sha = 'HEAD'``, and both the
bundle prerequisite check and the Git Data API need the exact commit.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from codaf.execution.sandbox import public_clone_url
from codaf.github.client import GitHubClient
from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.components import SLOT_PUBLISHER, ComponentContext, ComponentRegistry
from codaf.publisher.bundle_checker import BundleChecker
from codaf.publisher.github_publisher import GitHubPublisher

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_GIT_ERROR_CHARS = 300


class OriginUnavailableError(RuntimeError):
    """The public origin could not be fetched or does not hold the requested commit.

    ``transient`` is False for answers a retry cannot change (unsupported repo, invalid or
    missing branch); ``OriginUnreachableError`` (git failed or timed out) is transient.
    """

    transient = False


class OriginUnreachableError(OriginUnavailableError):
    """git could not reach the origin (network, DNS, 5xx, timeout): worth a retry."""

    transient = True


def _git_error(proc: subprocess.CompletedProcess[bytes]) -> str:
    text = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
    return (text[-1] if text else f"git exited {proc.returncode}")[:_GIT_ERROR_CHARS]


class OriginRepoCache:
    """Credential-free local bare mirrors of public GitHub repos, one per clone URL."""

    def __init__(
        self,
        root: Path | None = None,
        *,
        url_for: Callable[[str], str] = public_clone_url,
        allow_file_protocol: bool = False,
        timeout_seconds: float = 300.0,
        ls_remote_timeout_seconds: float = 30.0,
    ) -> None:
        # Default: a fresh 0700 directory private to this process. A predictable shared path
        # (e.g. /tmp/codaf_origins) could be pre-planted with a repo whose config runs commands.
        self._root = root or Path(tempfile.mkdtemp(prefix="codaf_origins_"))
        self._ls_remote_timeout = ls_remote_timeout_seconds
        self._url_for = url_for
        self._allow_file = allow_file_protocol
        self._timeout = timeout_seconds
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def root(self) -> Path:
        return self._root

    def _check_root(self) -> None:
        """The mirror root must be a real directory owned by us and closed to everyone else."""
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        st = os.lstat(self._root)
        if (
            stat.S_ISLNK(st.st_mode)
            or not stat.S_ISDIR(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_mode & 0o077
        ):
            raise OriginUnavailableError(
                f"origin mirror root {self._root} must be a 0700 directory owned by this user"
            )

    @staticmethod
    def hardened_git_command(
        home: Path, *args: str, allow_file_protocol: bool = False
    ) -> tuple[list[str], dict[str, str]]:
        """argv + env for one git call: no credentials, no config, no hooks, https only."""
        protocols = ["-c", "protocol.allow=never", "-c", "protocol.https.allow=always"]
        if allow_file_protocol:  # tests: a local bare repo stands in for github.com
            protocols += ["-c", "protocol.file.allow=always"]
        argv = [
            shutil.which("git") or "/usr/bin/git",
            *protocols,
            "-c",
            "credential.helper=",
            "-c",
            "core.hooksPath=/dev/null",
            # Repo-local config must not run commands either (a planted mirror, defense in depth)
            "-c",
            "core.alternateRefsCommand=",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "transfer.fsckObjects=true",
            "-c",
            "fetch.fsckObjects=true",
            *args,
        ]
        env = {
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "/bin/false",
        }
        return argv, env

    def _url(self, repo: str) -> str:
        try:
            return self._url_for(repo)
        except Exception as exc:  # SandboxRunError for anything but a public GitHub repo
            raise OriginUnavailableError(str(exc)) from exc

    def _git(
        self, cwd: Path, *args: str, timeout: float | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        home = Path(tempfile.mkdtemp(prefix="codaf_git_home_"))
        try:
            argv, env = self.hardened_git_command(
                home, *args, allow_file_protocol=self._allow_file
            )
            return subprocess.run(  # noqa: S603 - fixed argv, no shell
                argv,
                cwd=cwd,
                env=env,
                capture_output=True,
                check=False,
                timeout=self._timeout if timeout is None else timeout,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise OriginUnreachableError(f"git timed out after {exc.timeout:.0f}s") from exc
        finally:
            shutil.rmtree(home, ignore_errors=True)

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    async def resolve_ref(self, repo: str, branch: str) -> str:
        """The commit ``refs/heads/<branch>`` points at on the public origin right now."""
        if not _BRANCH_RE.match(branch) or ".." in branch:
            raise OriginUnavailableError(f"invalid branch name {branch!r}")
        url = self._url(repo)
        ref = f"refs/heads/{branch}"
        proc = await asyncio.to_thread(
            lambda: self._git(
                Path(tempfile.gettempdir()),
                "ls-remote",
                "--",
                url,
                ref,
                timeout=self._ls_remote_timeout,
            )
        )
        if proc.returncode != 0:
            raise OriginUnreachableError(_git_error(proc))
        for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
            sha, _, name = line.partition("\t")
            if name.strip() == ref and _SHA_RE.match(sha.strip()):
                return sha.strip()
        raise OriginUnavailableError(f"branch {branch!r} not found on {repo}")

    def _has_commit(self, mirror: Path, sha: str) -> bool:
        return self._git(mirror, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0

    def _ensure_sync(self, url: str, mirror: Path, sha: str) -> Path:
        self._check_root()
        if mirror.is_symlink():
            raise OriginUnavailableError("origin mirror path is a symlink")
        if mirror.exists() and self._has_commit(mirror, sha):
            return mirror
        if not mirror.exists():
            staging = Path(tempfile.mkdtemp(prefix="clone_", dir=self._root))
            try:
                proc = self._git(
                    self._root, "clone", "--bare", "--quiet", "--no-tags", "--", url,
                    str(staging / "m"),
                )
                if proc.returncode != 0:
                    raise OriginUnreachableError(_git_error(proc))
                os.replace(staging / "m", mirror)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        if not self._has_commit(mirror, sha):
            proc = self._git(
                mirror, "fetch", "--quiet", "--no-tags", "--", url, "+refs/heads/*:refs/heads/*"
            )
            if proc.returncode != 0:
                raise OriginUnreachableError(_git_error(proc))
        if not self._has_commit(mirror, sha):
            # GitHub serves any reachable commit by id, e.g. a base on a deleted branch.
            self._git(mirror, "fetch", "--quiet", "--no-tags", "--", url, sha)
        if not self._has_commit(mirror, sha):
            raise OriginUnavailableError(f"commit {sha[:12]} is not on the public origin")
        return mirror

    async def ensure(self, repo: str, base_sha: str) -> Path:
        """A local bare mirror of ``repo`` that holds ``base_sha``."""
        sha = (base_sha or "").strip().lower()
        if not _SHA_RE.match(sha):
            raise OriginUnavailableError(f"base_sha {base_sha!r} is not a commit id")
        url = self._url(repo)
        key = hashlib.sha256(url.encode()).hexdigest()[:24]
        async with self._lock(key):
            return await asyncio.to_thread(self._ensure_sync, url, self._root / f"{key}.git", sha)


class RunPublisher(GitHubPublisher):
    """``GitHubPublisher`` over the boot ``GitHubTokenVault`` and a public ``OriginRepoCache``."""

    def __init__(
        self,
        *,
        vault: GitHubTokenVault,
        origins: OriginRepoCache | None = None,
        checker: BundleChecker | None = None,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(gh=GitHubClient(vault, transport=transport), checker=checker)
        self._vault = vault
        self._origins = origins or OriginRepoCache()

    @property
    def vault(self) -> GitHubTokenVault:
        return self._vault

    def _github_connected(self) -> bool:
        return bool(self._vault.status().get("authenticated"))

    async def _origin_for(self, repo: str, base_sha: str) -> Path:
        return await self._origins.ensure(repo, base_sha)

    async def resolve_base_sha(self, repo: str, base_branch: str) -> str:
        """Pin a run's base to the public default branch head.

        Raises ``OriginUnavailableError`` when the origin or branch cannot be read.
        """
        return await self._origins.resolve_ref(repo, base_branch)


def build_run_publisher(ctx: ComponentContext) -> RunPublisher:
    """``publisher`` slot factory: a ``RunPublisher`` over ``ctx.github_vault``."""
    vault: Any = ctx.github_vault
    if not isinstance(vault, GitHubTokenVault):
        raise ValueError("codaf.publisher.run_publisher needs ComponentContext.github_vault")
    return RunPublisher(vault=vault)


def register_components(registry: ComponentRegistry) -> None:
    """Register the ``publisher`` slot unless a test already overrode it."""
    if not registry.is_overridden(SLOT_PUBLISHER):
        registry.register(SLOT_PUBLISHER, build_run_publisher)
