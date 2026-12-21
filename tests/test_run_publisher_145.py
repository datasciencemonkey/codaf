"""TDD (#145): the ``publisher`` slot: BundleChecker, then the PR in-process via the token vault.

Local bare git repos stand in for the public GitHub origin and ``httpx.MockTransport`` for the
GitHub REST + Git Data API. No live GitHub or Databricks calls.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.components import ComponentContext
from codaf.publisher.bundle_checker import BundleCheckResult
from codaf.publisher.run_publisher import (
    OriginRepoCache,
    OriginUnavailableError,
    OriginUnreachableError,
    RunPublisher,
    build_run_publisher,
)

REPO = "acme/connector"


def _git(cwd: Path, *args: str) -> str:
    git_bin = shutil.which("git") or "/usr/bin/git"
    res = subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(cwd),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Agent",
            "GIT_AUTHOR_EMAIL": "agent@example.com",
            "GIT_COMMITTER_NAME": "Agent",
            "GIT_COMMITTER_EMAIL": "agent@example.com",
        },
    )
    return res.stdout.strip()


class _Origin:
    """A bare 'public GitHub' origin plus a work clone that the 'agent' commits in."""

    def __init__(self, tmp_path: Path) -> None:
        self.bare = tmp_path / "origin.git"
        self.bare.mkdir()
        _git(self.bare, "init", "--bare", "-b", "main")
        self.work = tmp_path / "work"
        _git(tmp_path, "clone", str(self.bare), str(self.work))
        (self.work / "src").mkdir()
        (self.work / "src" / "app.py").write_text("VALUE = 1\n")
        _git(self.work, "add", ".")
        _git(self.work, "commit", "-m", "init")
        _git(self.work, "push", "-u", "origin", "main")
        self.base = _git(self.work, "rev-parse", "HEAD")
        self._tmp = tmp_path

    def advance(self, text: str) -> str:
        (self.work / "src" / "app.py").write_text(text)
        _git(self.work, "commit", "-am", f"upstream {text.strip()}")
        _git(self.work, "push", "origin", "main")
        self.base = _git(self.work, "rev-parse", "HEAD")
        return self.base

    def agent_bundle(self, branch: str, files: dict[str, str]) -> tuple[Path, str]:
        _git(self.work, "checkout", "-q", "-B", branch, self.base)
        for rel, text in files.items():
            path = self.work / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        _git(self.work, "add", ".")
        _git(self.work, "commit", "-m", "agent change")
        out = self._tmp / f"{branch.replace('/', '_')}.bundle"
        _git(self.work, "bundle", "create", str(out), f"{self.base}..{branch}")
        _git(self.work, "checkout", "-q", "main")
        return out, hashlib.sha256(out.read_bytes()).hexdigest()


class _GitHub:
    def __init__(self, *, fail: dict[str, httpx.Response] | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.bodies: dict[str, bytes] = {}  # the last request body per path
        self.fail = fail or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        self.bodies[path] = request.content
        for suffix, resp in self.fail.items():
            if path.endswith(suffix):
                return resp
        if request.method == "GET" and "/git/commits/" in path:
            return httpx.Response(200, json={"tree": {"sha": "tree-base"}})
        if request.method == "POST" and path.endswith("/git/blobs"):
            return httpx.Response(201, json={"sha": "blob-1"})
        if request.method == "POST" and path.endswith("/git/trees"):
            return httpx.Response(201, json={"sha": "tree-new"})
        if request.method == "POST" and path.endswith("/git/commits"):
            return httpx.Response(201, json={"sha": "commit-new"})
        if request.method == "POST" and path.endswith("/git/refs"):
            return httpx.Response(201, json={"ref": "refs/heads/x"})
        if request.method == "GET" and path.endswith("/pulls"):
            return httpx.Response(200, json=[])
        if request.method == "POST" and path.endswith("/pulls"):
            return httpx.Response(
                201, json={"number": 7, "html_url": f"https://github.com/{REPO}/pull/7"}
            )
        raise AssertionError(f"unexpected GitHub call {request.method} {path}")


def _vault(*, signed_in: bool = True) -> GitHubTokenVault:
    vault = GitHubTokenVault(client_id="Iv1.test")
    if signed_in:
        vault.set_token_for_testing("gho_test_memory_only", scopes=("repo",))
    return vault


def _publisher(
    origin: _Origin, tmp_path: Path, gh: _GitHub, *, vault: GitHubTokenVault | None = None
) -> RunPublisher:
    return RunPublisher(
        vault=vault or _vault(),
        origins=OriginRepoCache(
            tmp_path / "origins", url_for=lambda repo: str(origin.bare), allow_file_protocol=True
        ),
        transport=httpx.MockTransport(gh),
    )


def _kwargs(origin: _Origin, bundle: Path, sha: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "repo": REPO,
        "base_branch": "main",
        "base_sha": origin.base,
        "head_branch": "codaf/7-run_1",
        "issue_number": 7,
        "run_id": "run_1",
        "pr_title": "Bump VALUE",
        "pr_summary": "Automated delivery.",
        "bundle_path": bundle,
        "expected_bundle_sha256": sha,
        "ticket_paths": ["src/**"],
        "factory_allowed_paths": ["**"],
    }
    base.update(over)
    return base


async def test_a_clean_bundle_opens_the_pr_in_process(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    bundle, sha = origin.agent_bundle("codaf/7-run_1", {"src/app.py": "VALUE = 99\n"})
    gh = _GitHub()
    outcome = await _publisher(origin, tmp_path, gh).publish_run(**_kwargs(origin, bundle, sha))
    assert outcome.status == "in_review"
    assert outcome.pr_number == 7
    assert outcome.pr_url == f"https://github.com/{REPO}/pull/7"
    assert ("POST", f"/repos/{REPO}/pulls") in gh.calls
    assert ("GET", f"/repos/{REPO}/git/commits/{origin.base}") in gh.calls


async def test_resolve_base_sha_pins_the_default_branch_head(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    pub = _publisher(origin, tmp_path, _GitHub())
    assert await pub.resolve_base_sha(REPO, "main") == origin.base
    moved = origin.advance("VALUE = 2\n")
    assert await pub.resolve_base_sha(REPO, "main") == moved
    with pytest.raises(OriginUnavailableError):
        await pub.resolve_base_sha(REPO, "no-such-branch")
    with pytest.raises(OriginUnavailableError):
        await pub.resolve_base_sha(REPO, "--upload-pack=evil")


async def test_the_origin_mirror_fetches_a_base_that_moved_after_the_first_clone(
    tmp_path: Path,
) -> None:
    origin = _Origin(tmp_path)
    pub = _publisher(origin, tmp_path, _GitHub())
    first, sha1 = origin.agent_bundle("codaf/7-run_1", {"src/app.py": "VALUE = 99\n"})
    assert (await pub.publish_run(**_kwargs(origin, first, sha1))).status == "in_review"
    origin.advance("VALUE = 3\n")
    second, sha2 = origin.agent_bundle("codaf/7-run_2", {"src/app.py": "VALUE = 100\n"})
    outcome = await pub.publish_run(
        **_kwargs(origin, second, sha2, head_branch="codaf/7-run_2", run_id="run_2")
    )
    assert outcome.status == "in_review", outcome.reasons


async def test_a_bundle_that_breaks_policy_is_rejected_before_any_github_call(
    tmp_path: Path,
) -> None:
    origin = _Origin(tmp_path)
    bundle, sha = origin.agent_bundle("codaf/7-run_1", {".github/workflows/x.yml": "on: push\n"})
    gh = _GitHub()
    outcome = await _publisher(origin, tmp_path, gh).publish_run(**_kwargs(origin, bundle, sha))
    assert outcome.status == "needs_human"
    assert any("denied path" in r for r in outcome.reasons)
    assert gh.calls == []


async def test_zero_commits_records_no_changes(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    bundle, sha = origin.agent_bundle("codaf/7-run_1", {"src/app.py": "VALUE = 99\n"})

    class _Checker:
        async def check_bundle_async(self, **kwargs: Any) -> BundleCheckResult:
            return BundleCheckResult(False, ["Bundle contains zero commits above base_sha"])

    gh = _GitHub()
    pub = _publisher(origin, tmp_path, gh)
    pub._checker = _Checker()  # type: ignore[assignment]
    outcome = await pub.publish_run(**_kwargs(origin, bundle, sha))
    assert outcome.status == "no_changes"
    assert gh.calls == []


async def test_github_not_connected_is_a_clear_reason_not_not_configured(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    bundle, sha = origin.agent_bundle("codaf/7-run_1", {"src/app.py": "VALUE = 99\n"})
    gh = _GitHub()
    pub = _publisher(origin, tmp_path, gh, vault=_vault(signed_in=False))
    outcome = await pub.publish_run(**_kwargs(origin, bundle, sha))
    assert outcome.status == "needs_human"
    assert outcome.reasons == (
        "GitHub is not connected, so the pull request was not opened. Connect GitHub in "
        "Settings, then retry the run.",
    )
    assert gh.calls == []
    assert all("not configured" not in r for r in outcome.reasons)


async def test_a_repo_saved_as_a_github_url_publishes_to_its_owner_name(tmp_path: Path) -> None:
    # #282: run_da222c88067c's factory held the URL, so every call was /repos/https://... (404)
    origin = _Origin(tmp_path)
    bundle, sha = origin.agent_bundle("codaf/7-run_1", {"src/app.py": "VALUE = 99\n"})
    gh = _GitHub()
    outcome = await _publisher(origin, tmp_path, gh).publish_run(
        **_kwargs(origin, bundle, sha, repo=f"https://github.com/{REPO}")
    )
    assert outcome.status == "in_review", outcome.reasons
    assert gh.calls and all(path.startswith(f"/repos/{REPO}/") for _method, path in gh.calls)


@pytest.mark.parametrize(
    ("fail", "reason"),
    [
        (
            {"/pulls": httpx.Response(403, json={"message": "Resource not accessible"})},
            f"GitHub refused to open the pull request on {REPO} (HTTP 403: Resource not "
            f"accessible). Check that the GitHub account you connected can push to {REPO} and "
            "that its branch main exists, then retry the run.",
        ),
        (  # what the owner saw: GitHub hides a repo the token cannot use behind a 404
            {"/git/blobs": httpx.Response(404, json={"message": "Not Found"})},
            f"GitHub could not find {REPO} for the account you connected (HTTP 404), so the "
            "pull request was not opened. Check the factory's repo name and that this GitHub "
            "account can push to it, then retry the run.",
        ),
    ],
    ids=["403", "404"],
)
async def test_a_github_api_rejection_names_the_repo_in_plain_words(
    tmp_path: Path, fail: dict[str, httpx.Response], reason: str
) -> None:
    origin = _Origin(tmp_path)
    bundle, sha = origin.agent_bundle("codaf/7-run_1", {"src/app.py": "VALUE = 99\n"})
    gh = _GitHub(fail=fail)
    outcome = await _publisher(origin, tmp_path, gh).publish_run(**_kwargs(origin, bundle, sha))
    assert outcome.status == "needs_human"
    assert outcome.reasons == (reason,)


async def test_an_unreachable_origin_is_a_failure_reason(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    bundle, sha = origin.agent_bundle("codaf/7-run_1", {"src/app.py": "VALUE = 99\n"})
    pub = RunPublisher(
        vault=_vault(),
        origins=OriginRepoCache(
            tmp_path / "origins",
            url_for=lambda repo: str(tmp_path / "missing.git"),
            allow_file_protocol=True,
        ),
        transport=httpx.MockTransport(_GitHub()),
    )
    outcome = await pub.publish_run(**_kwargs(origin, bundle, sha))
    assert outcome.status == "needs_human"
    assert outcome.reasons[0].startswith(f"Could not fetch {REPO} to check the bundle")


async def test_the_origin_cache_only_speaks_https_by_default(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    cache = OriginRepoCache(tmp_path / "origins", url_for=lambda repo: str(origin.bare))
    with pytest.raises(OriginUnavailableError):
        await cache.ensure(REPO, origin.base)
    with pytest.raises(OriginUnavailableError):
        await OriginRepoCache(tmp_path / "o2").ensure("not a repo slug", origin.base)


def test_git_runs_with_no_credentials_and_only_https_allowed() -> None:
    argv, env = OriginRepoCache.hardened_git_command(Path("/tmp"), "ls-remote", "x")
    assert "protocol.allow=never" in argv and "protocol.https.allow=always" in argv
    assert "credential.helper=" in argv and "core.hooksPath=/dev/null" in argv
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null" and env["GIT_TERMINAL_PROMPT"] == "0"
    assert not any("TOKEN" in k or "GH_" in k for k in env)


def _ctx(**over: Any) -> ComponentContext:
    base: dict[str, Any] = {
        "settings": SimpleNamespace(),
        "workspace_host": "https://ws.example.com",
        "pool": object(),
        "cred_store": object(),
        "owner_workspace_user": "owner",
    }
    base.update(over)
    return ComponentContext(**base)


def test_the_slot_factory_builds_a_publisher_over_the_boot_vault() -> None:
    vault = _vault()
    pub = build_run_publisher(_ctx(github_vault=vault))
    assert isinstance(pub, RunPublisher) and pub.vault is vault
    with pytest.raises(ValueError, match="github_vault"):
        build_run_publisher(_ctx())


async def test_pin_errors_say_whether_a_retry_can_help(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    gone = OriginRepoCache(
        tmp_path / "o1", url_for=lambda r: str(tmp_path / "missing.git"), allow_file_protocol=True
    )
    with pytest.raises(OriginUnreachableError) as unreachable:
        await gone.resolve_ref(REPO, "main")
    assert unreachable.value.transient is True
    ok = OriginRepoCache(
        tmp_path / "o2", url_for=lambda r: str(origin.bare), allow_file_protocol=True
    )
    with pytest.raises(OriginUnavailableError) as missing:
        await ok.resolve_ref(REPO, "nope")
    assert missing.value.transient is False
    with pytest.raises(OriginUnavailableError) as bad_repo:
        await OriginRepoCache(tmp_path / "o3").resolve_ref("not a repo", "main")
    assert bad_repo.value.transient is False


async def test_a_mirror_root_another_user_could_plant_is_refused(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o777)
    shared.chmod(0o777)
    cache = OriginRepoCache(shared, url_for=lambda r: str(origin.bare), allow_file_protocol=True)
    with pytest.raises(OriginUnavailableError, match="mirror root"):
        await cache.ensure(REPO, origin.base)
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    (tmp_path / "elsewhere").mkdir(mode=0o700)
    cache = OriginRepoCache(link, url_for=lambda r: str(origin.bare), allow_file_protocol=True)
    with pytest.raises(OriginUnavailableError, match="mirror root"):
        await cache.ensure(REPO, origin.base)


def test_the_default_mirror_root_is_private_to_this_process() -> None:
    a, b = OriginRepoCache(), OriginRepoCache()
    assert a.root != b.root
    assert a.root.name.startswith("codaf_origins_")
    assert (a.root.stat().st_mode & 0o077) == 0


def test_mirror_git_ignores_repo_config_that_runs_commands() -> None:
    argv, _ = OriginRepoCache.hardened_git_command(Path("/tmp"), "fetch")
    assert "core.alternateRefsCommand=" in argv and "core.fsmonitor=false" in argv
