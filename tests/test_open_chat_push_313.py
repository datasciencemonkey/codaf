"""TDD (#313): an open chat's later pushes go to the same PR, never over GitHub's own changes.

The #145 rigs: a local bare repo stands in for the public origin, and a stateful fake of the
GitHub REST + Git Data API (refs, commits, PRs) sits behind ``httpx.MockTransport``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from codaf.github.client import FileChange
from codaf.publisher.github_publisher import ChatPushState
from codaf.publisher.matters import matters_for
from test_run_publisher_145 import REPO, _git, _Origin, _publisher, _vault

BRANCH = "codaf/7-run_1"
PR_CHANGED = "The PR changed on GitHub. Ask the worker to pull it in."
RECONNECT = "Reconnect GitHub to update the PR"


class _GitHubState:
    """Refs, commits and PRs, as GitHub keeps them: a PATCH that is not a fast-forward is
    refused, as with ``force: false``."""

    def __init__(self, main_head: str) -> None:
        self.refs: dict[str, str] = {"main": main_head}
        self.parents: dict[str, list[str]] = {}
        self.trees: dict[str, dict[str, Any]] = {}
        self.prs: dict[int, dict[str, Any]] = {}
        self.files_on_main: dict[str, str] = {}  # path -> blob sha, for the contents API
        self.messages: dict[str, str] = {}
        self.refuse_next_pr = False
        self.calls: list[tuple[str, str]] = []
        self._n = 0

    def _next(self, kind: str) -> str:
        self._n += 1
        return f"{kind}{self._n:02d}".ljust(40, "0")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        body = json.loads(request.content) if request.content else None
        prefix = f"/repos/{REPO}"
        rel = path.removeprefix(prefix)
        if method == "GET" and rel.startswith("/git/commits/"):
            sha = rel.rsplit("/", 1)[1]
            return httpx.Response(200, json={"tree": {"sha": "tree-of-" + sha},
                                             "message": self.messages.get(sha, "")})
        if method == "POST" and rel == "/git/blobs":
            return httpx.Response(201, json={"sha": self._next("b")})
        if method == "POST" and rel == "/git/trees":
            sha = self._next("t")
            self.trees[sha] = body
            return httpx.Response(201, json={"sha": sha})
        if method == "POST" and rel == "/git/commits":
            sha = self._next("c")
            self.parents[sha] = list(body["parents"])
            self.messages[sha] = body["message"]
            self.trees[sha] = self.trees[body["tree"]]
            return httpx.Response(201, json={"sha": sha})
        if method == "POST" and rel == "/git/refs":
            name = body["ref"].removeprefix("refs/heads/")
            if name in self.refs:
                return httpx.Response(422, json={"message": "Reference already exists"})
            self.refs[name] = body["sha"]
            return httpx.Response(201, json={"ref": body["ref"]})
        if method == "PATCH" and rel.startswith("/git/refs/heads/"):
            name = rel.removeprefix("/git/refs/heads/")
            assert body["force"] is False
            if self.refs.get(name) not in self.parents.get(body["sha"], []):
                return httpx.Response(422, json={"message": "Update is not a fast forward"})
            self.refs[name] = body["sha"]
            return httpx.Response(200, json={})
        if method == "GET" and rel.startswith("/git/ref/heads/"):
            name = rel.removeprefix("/git/ref/heads/")
            if name not in self.refs:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"object": {"sha": self.refs[name]}})
        if method == "GET" and rel.startswith("/contents/"):
            blob = self.files_on_main.get(rel.removeprefix("/contents/"))
            if blob is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"type": "file", "sha": blob})
        if method == "GET" and rel == "/pulls":
            head = request.url.params["head"].split(":", 1)[1]
            open_prs = [
                {"number": n, "html_url": p["url"]} for n, p in self.prs.items()
                if p["head"] == head and p["state"] == "open"
            ]
            return httpx.Response(200, json=open_prs)
        if method == "POST" and rel == "/pulls":
            if self.refuse_next_pr:
                self.refuse_next_pr = False
                return httpx.Response(502, json={"message": "Server Error"})
            number = 7 + len(self.prs)
            url = f"https://github.com/{REPO}/pull/{number}"
            self.prs[number] = {"head": body["head"], "base": body["base"], "state": "open",
                                "url": url, "title": body["title"], "body": body["body"]}
            return httpx.Response(201, json={"number": number, "html_url": url})
        if method == "GET" and rel.startswith("/pulls/"):
            pr = self.prs[int(rel.rsplit("/", 1)[1])]
            return httpx.Response(200, json={"state": pr["state"],
                                             "merged": pr.get("merged", False)})
        raise AssertionError(f"unexpected GitHub call {method} {path}")


def _commit(origin: _Origin, files: dict[str, str | None]) -> tuple[Path, str, str]:
    """One more commit on the agent's branch (a None deletes the file); its full bundle."""
    _git(origin.work, "checkout", "-q", BRANCH)
    for rel, text in files.items():
        path = origin.work / rel
        if text is None:
            _git(origin.work, "rm", "-q", rel)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(origin.work, "add", "-A")
    _git(origin.work, "commit", "-q", "-m", "chat change")
    head = _git(origin.work, "rev-parse", "HEAD")
    out = origin.work.parent / f"update-{head[:8]}.bundle"
    _git(origin.work, "bundle", "create", str(out), f"{origin.base}..{BRANCH}")
    _git(origin.work, "checkout", "-q", "main")
    return out, hashlib.sha256(out.read_bytes()).hexdigest(), head


def _side_commit(origin: _Origin, files: dict[str, str]) -> str:
    """A commit on top of the agent's branch that the branch itself does not hold (yet)."""
    _git(origin.work, "checkout", "-q", "-B", "side", BRANCH)
    for rel, text in files.items():
        (origin.work / rel).write_text(text)
    _git(origin.work, "add", "-A")
    _git(origin.work, "commit", "-q", "-m", "suggestion")
    sha = _git(origin.work, "rev-parse", "HEAD")
    _git(origin.work, "checkout", "-q", "main")
    return sha


def _start(origin: _Origin) -> None:
    _git(origin.work, "checkout", "-q", "-B", BRANCH, origin.base)
    _git(origin.work, "checkout", "-q", "main")


def _no_pr_yet(origin: _Origin) -> ChatPushState:
    return ChatPushState(
        head_branch=BRANCH, pr_number=None, pr_url=None, pushed_head=None,
        pushed_worker_head=None, tree_base_sha=origin.base, tree_base_worker_head=origin.base,
        follow_ups=0,
    )


async def _push(pub: Any, origin: _Origin, state: ChatPushState, bundle: Path, sha: str,
                **over: Any) -> Any:
    kwargs: dict[str, Any] = {
        "repo": REPO, "base_branch": "main", "base_sha": origin.base, "branch": BRANCH,
        "issue_number": 7, "run_id": "run_1", "pr_title": "Bump VALUE", "bundle_path": bundle,
        "expected_bundle_sha256": sha, "ticket_paths": ["**"], "factory_allowed_paths": ["**"],
        "state": state,
    }
    kwargs.update(over)
    return await pub.push_update(**kwargs)


async def test_later_pushes_parent_on_the_last_pushed_head_and_keep_the_pr(tmp_path: Path) -> None:
    origin = _Origin(tmp_path)
    gh = _GitHubState(origin.base)
    pub = _publisher(origin, tmp_path, gh)  # type: ignore[arg-type]
    _start(origin)

    # "No changes" first: the chat's first push with changes opens the PR
    bundle, sha, head1 = _commit(origin, {"src/app.py": "VALUE = 2\n"})
    first = await _push(pub, origin, _no_pr_yet(origin), bundle, sha)
    assert first.status == "opened", first.reasons
    assert first.state.pr_number == 7 and first.state.pushed_worker_head == head1
    assert gh.parents[first.state.pushed_head] == [origin.base]

    # The next update parents on that push (a fast-forward), to the same branch and PR
    bundle, sha, head2 = _commit(origin, {"uv.lock": "httpx==0.28\n", "src/app.py": None})
    later = await _push(pub, origin, first.state, bundle, sha)
    assert later.status == "pushed", later.reasons
    assert gh.parents[later.state.pushed_head] == [first.state.pushed_head]
    assert gh.refs[BRANCH] == later.state.pushed_head and len(gh.prs) == 1
    assert (later.state.pr_number, later.state.pushed_worker_head) == (7, head2)
    # The tree is the run's base plus every change since it
    entries = {e["path"]: e["sha"] for e in gh.trees[later.state.pushed_head]["tree"]}
    assert set(entries) == {"uv.lock", "src/app.py"} and entries["src/app.py"] is None
    # Matters: this update's own changes, read from the bundle the app checked
    assert [m.kind for m in later.matters] == ["dependency", "deletion"]

    # Nothing new since: nothing pushed
    again = await _push(pub, origin, later.state, bundle, sha)
    assert again.status == "no_changes" and gh.refs[BRANCH] == later.state.pushed_head


async def test_a_push_that_landed_before_its_pr_failed_is_built_on_not_held_as_changed(
    tmp_path: Path,
) -> None:
    origin = _Origin(tmp_path)
    gh = _GitHubState(origin.base)
    pub = _publisher(origin, tmp_path, gh)  # type: ignore[arg-type]
    _start(origin)
    gh.refuse_next_pr = True
    bundle, sha, _ = _commit(origin, {"src/app.py": "VALUE = 2\n"})
    failed = await _push(pub, origin, _no_pr_yet(origin), bundle, sha)
    assert failed.status == "held" and failed.state is None
    landed = gh.refs[BRANCH]  # the commit got there; the PR did not open

    bundle, sha, _ = _commit(origin, {"src/app.py": "VALUE = 3\n"})
    out = await _push(pub, origin, _no_pr_yet(origin), bundle, sha)
    assert out.status == "opened", out.reasons
    assert gh.parents[out.state.pushed_head] == [landed] and len(gh.prs) == 1


async def test_a_pr_branch_changed_on_github_is_held_until_the_worker_pulls_it_in(
    tmp_path: Path,
) -> None:
    origin = _Origin(tmp_path)
    gh = _GitHubState(origin.base)
    pub = _publisher(origin, tmp_path, gh)  # type: ignore[arg-type]
    _start(origin)
    bundle, sha, _ = _commit(origin, {"src/app.py": "VALUE = 2\n"})
    first = await _push(pub, origin, _no_pr_yet(origin), bundle, sha)

    # A review suggestion committed on GitHub: never overwritten while the worker lacks it
    suggestion = _side_commit(origin, {"src/review.py": "OK = 1\n"})
    gh.refs[BRANCH] = suggestion
    gh.parents[suggestion] = [first.state.pushed_head]
    bundle, sha, _ = _commit(origin, {"src/more.py": "X = 1\n"})
    held = await _push(pub, origin, first.state, bundle, sha)
    assert (held.status, held.reasons, held.retry) == ("held", (PR_CHANGED,), False)
    assert gh.refs[BRANCH] == suggestion

    # The worker pulled it in (the public origin has it): the push builds on GitHub's commit
    _git(origin.work, "checkout", "-q", BRANCH)
    _git(origin.work, "rebase", "-q", suggestion)
    _git(origin.work, "checkout", "-q", "main")
    bundle, sha, _ = _commit(origin, {"src/last.py": "Y = 1\n"})
    pushed = await _push(pub, origin, first.state, bundle, sha)
    assert pushed.status == "pushed", pushed.reasons
    assert gh.parents[pushed.state.pushed_head] == [suggestion]


@pytest.mark.parametrize("conflict", [False, True])
async def test_a_merged_pr_gets_a_follow_up_pr_from_the_new_default_branch_head(
    tmp_path: Path, conflict: bool
) -> None:
    origin = _Origin(tmp_path)
    gh = _GitHubState(origin.base)
    pub = _publisher(origin, tmp_path, gh)  # type: ignore[arg-type]
    _start(origin)
    bundle, sha, _ = _commit(origin, {"src/app.py": "VALUE = 2\n"})
    first = await _push(pub, origin, _no_pr_yet(origin), bundle, sha)
    gh.prs[7].update(state="closed", merged=True)
    gh.refs["main"] = "e" * 40  # the merge on the default branch
    app_blob = _git(origin.work, "rev-parse", f"{BRANCH}:src/app.py")
    gh.files_on_main["src/app.py"] = "d" * 40 if conflict else app_blob

    bundle, sha, head = _commit(origin, {"src/app.py": "VALUE = 3\n"})
    out = await _push(pub, origin, first.state, bundle, sha)
    if conflict:  # someone changed it on the default branch after the merge
        assert out.status == "held" and "src/app.py" in out.reasons[0]
        return
    assert out.status == "follow_up", out.reasons
    new = out.state
    assert (new.head_branch, new.pr_number, new.follow_ups) == (f"{BRANCH}-2", 8, 1)
    assert gh.parents[new.pushed_head] == ["e" * 40] and gh.prs[8]["base"] == "main"
    # Only what changed since the merged push, on the new head's tree
    tree = gh.trees[new.pushed_head]
    assert tree["base_tree"] == "tree-of-" + "e" * 40
    assert [e["path"] for e in tree["tree"]] == ["src/app.py"]
    assert (new.tree_base_sha, new.tree_base_worker_head, new.pushed_worker_head) == (
        "e" * 40, first.state.pushed_worker_head, head,
    )


@pytest.mark.parametrize("why", ["closed", "disconnected"])
async def test_pushes_stop_on_a_pr_closed_unmerged_and_wait_while_github_is_disconnected(
    tmp_path: Path, why: str
) -> None:
    origin = _Origin(tmp_path)
    gh = _GitHubState(origin.base)
    vault = _vault()
    pub = _publisher(origin, tmp_path, gh, vault=vault)  # type: ignore[arg-type]
    _start(origin)
    bundle, sha, _ = _commit(origin, {"src/app.py": "VALUE = 2\n"})
    first = await _push(pub, origin, _no_pr_yet(origin), bundle, sha)
    if why == "closed":
        gh.prs[7]["state"] = "closed"
    else:
        vault.clear()
    bundle, sha, _ = _commit(origin, {"src/app.py": "VALUE = 3\n"})
    out = await _push(pub, origin, first.state, bundle, sha)
    if why == "closed":
        assert out.status == "stopped" and "closed without merging" in out.reasons[0]
    else:
        assert (out.status, out.reasons, out.retry) == ("held", (RECONNECT,), True)
    assert gh.refs[BRANCH] == first.state.pushed_head


def test_matters_come_from_the_checked_changes_never_from_the_worker() -> None:
    changes = [
        FileChange("pyproject.toml", b"[project]\n"),
        FileChange("frontend/package-lock.json", b"{}"),
        FileChange("backend/db/migrations/0042_add_col.sql", b"ALTER TABLE x", old_sha=None),
        FileChange(".gitlab-ci.yml", b"stages: []"),
        FileChange("docs/old.md", None, old_sha="a" * 40),
        FileChange("src/app.py", b"VALUE = 2\n", old_sha="b" * 40),
    ]
    got = [(m.kind, m.text) for m in matters_for(changes, blocked=2)]
    assert got == [
        ("dependency", "Changes dependencies: pyproject.toml, frontend/package-lock.json"),
        ("migration", "Adds a migration: backend/db/migrations/0042_add_col.sql"),
        ("ci", "Changes CI files: .gitlab-ci.yml"),
        ("deletion", "Deletes 1 file: docs/old.md"),
        ("blocked_command", "A guardrail blocked 2 commands in this update"),
    ]
    assert matters_for([FileChange("src/app.py", b"x", old_sha="b" * 40)]) == []
