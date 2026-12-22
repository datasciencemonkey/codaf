"""Idempotent in-process GitHubPublisher pairing BundleChecker with GitHubClient Git Data API.

Outcomes (#145): ``in_review`` (PR opened), ``no_changes`` (the bundle holds no commits above
``base_sha``: nothing to publish), or ``needs_human`` with plain, token-free reasons. Every
GitHub failure becomes a reason instead of an exception, so the worker records why.

**An open chat's later pushes (#313, ``push_update``).** Each update the worker's chat leaves is
a full ``base_sha..branch`` bundle and goes through the same ``BundleChecker`` as the first
publish. It then goes to the same head branch and PR, as one commit whose parent is the PR
branch's head where the app last left it, so GitHub takes it as a fast-forward (``force:
false``). A branch GitHub changed since (a review suggestion committed, "Update branch") is never
overwritten: the push is held until the worker's own history holds that commit (it pulled it
in). A merged PR gets a follow-up PR from a fresh branch on the default branch's new head, with
only what changed since the merged push; a PR closed without merging stops the pushes. While
GitHub is disconnected the push waits.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from codaf.db.repos import is_chat_issue
from codaf.github.client import FileChange, GitHubClient, SignedCommitRequiredError
from codaf.github.errors import GitHubAPIError, GitHubRateLimitError, GitHubTransportError
from codaf.github.public_repo import owner_name
from codaf.github.vault import GitHubAuthError
from codaf.publisher.bundle_checker import BundleChecker, BundleCheckPolicy, BundleCheckResult
from codaf.publisher.matters import Matter, matters_for

ZERO_COMMITS_REASON = "Bundle contains zero commits above base_sha"
GITHUB_NOT_CONNECTED_REASON = (
    "GitHub is not connected, so the pull request was not opened. Connect GitHub in Settings, "
    "then retry the run."
)
_MAX_REASON_CHARS = 500
# #313: why an open chat's newest changes are not on the PR (ChatView.push_held_reason)
RECONNECT_GITHUB_REASON = "Reconnect GitHub to update the PR"
PR_CHANGED_REASON = "The PR changed on GitHub. Ask the worker to pull it in."
PR_CLOSED_REASON = (
    "The PR was closed without merging, so the chat's changes are not pushed any more."
)
HISTORY_REWRITTEN_REASON = (
    "The worker rewrote the history the follow-up PR builds on, so its changes can't be worked"
    " out. Start a new run for more changes."
)
FOLLOW_UP_MAX_PATHS = 100


@dataclass(frozen=True, slots=True)
class PublishOutcome:
    status: str  # "in_review" | "no_changes" | "needs_human"
    pr_number: int | None = None
    pr_url: str | None = None
    reasons: tuple[str, ...] = ()
    # #313: the commit pushed, the worker's own head it carries, and the update's matters
    commit_sha: str | None = None
    worker_head: str | None = None
    matters: tuple[Matter, ...] = ()


class ChatPushState(NamedTuple):
    """Where an open chat's PR stands (#313): the branch and PR pushes go to, the GitHub commit
    the branch was last pushed to and the worker's head it carried, and the tree pushes build
    on (the run's base; for a follow-up PR the default branch's head it started from, which
    holds the tree of the worker's merged head)."""

    head_branch: str
    pr_number: int | None
    pr_url: str | None
    pushed_head: str | None
    pushed_worker_head: str | None
    tree_base_sha: str
    tree_base_worker_head: str
    follow_ups: int


@dataclass(frozen=True, slots=True)
class PushOutcome:
    """``pushed`` (to the same PR), ``opened`` (the first PR, after "no changes"),
    ``follow_up`` (a new PR after a merge), ``no_changes``, ``held`` (``retry``: it may clear by
    itself, e.g. GitHub reconnects), ``rejected`` (the bundle check), or ``stopped`` (the PR was
    closed without merging). ``state`` is the new push state after a push."""

    status: str
    reasons: tuple[str, ...] = ()
    state: ChatPushState | None = None
    matters: tuple[Matter, ...] = ()
    retry: bool = False


def _held(reason: str, *, retry: bool, matters: tuple[Matter, ...] = ()) -> PushOutcome:
    return PushOutcome("held", (reason[:_MAX_REASON_CHARS],), matters=matters, retry=retry)


def _needs_human(reason: str) -> PublishOutcome:
    return PublishOutcome(status="needs_human", reasons=(reason[:_MAX_REASON_CHARS],))


def _github_refused(exc: GitHubAPIError, *, repo: str, base_branch: str) -> str:
    """Why GitHub refused, in the owner's words, naming the repo it tried (#282). The message is
    token-free (``safe_upstream_message``)."""
    if exc.status_code == 404:  # GitHub answers 404, not 403, for a repo the token cannot use
        return (
            f"GitHub could not find {repo} for the account you connected (HTTP 404), so the "
            "pull request was not opened. Check the factory's repo name and that this GitHub "
            "account can push to it, then retry the run."
        )
    return (
        f"GitHub refused to open the pull request on {repo} (HTTP {exc.status_code}: "
        f"{exc.message}). Check that the GitHub account you connected can push to {repo} and "
        f"that its branch {base_branch} exists, then retry the run."
    )


class GitHubPublisher:
    """Validates result.bundle in a bare quarantine repo then pushes & opens PR in-process."""

    def __init__(
        self,
        *,
        gh: GitHubClient,
        checker: BundleChecker | None = None,
    ) -> None:
        self._gh = gh
        self._checker = checker or BundleChecker()

    async def _origin_for(self, repo: str, base_sha: str) -> Path:
        """The local bare origin holding ``base_sha``. Subclasses fetch it (``RunPublisher``)."""
        raise LookupError("no origin bare repository was given")

    def github_connected(self) -> bool:
        """Whether a pull request can be opened now (the worker starts no run until then, #258)."""
        return True

    async def pull_request_state(self, repo: str, number: int) -> str | None:
        """What GitHub says of a PR this app opened (#220): ``open``, ``merged`` or ``closed``.

        In process through the vault's in-memory token; None while GitHub is not connected.
        GitHub errors propagate (token-free messages, ``codaf.github.errors``).
        """
        if not self.github_connected():
            return None
        return await self._gh.pull_request_state(repo, number)

    async def origin_for(self, repo: str, base_sha: str) -> Path:
        """The local bare origin holding ``base_sha`` (the evidence pack rebuilds its tree)."""
        return await self._origin_for(repo, base_sha)

    async def publish_run(
        self,
        *,
        repo: str,
        base_branch: str,
        base_sha: str,
        head_branch: str,
        issue_number: int,
        run_id: str,
        pr_title: str,
        pr_summary: str,
        bundle_path: Path,
        expected_bundle_sha256: str,
        ticket_paths: list[str],
        factory_allowed_paths: list[str],
        origin_bare_path: Path | None = None,
        policy: BundleCheckPolicy | None = None,
        blocked: int = 0,
    ) -> PublishOutcome:
        repo = owner_name(repo)  # a factory saved before #282 may hold the repo's URL
        if origin_bare_path is None:
            try:
                origin_bare_path = await self._origin_for(repo, base_sha)
            except Exception as exc:  # noqa: BLE001 - the reason is recorded, never raised
                return _needs_human(f"Could not fetch {repo} to check the bundle: {exc}")

        checked = await self._checker.check_bundle_async(
            origin_bare_path=origin_bare_path,
            bundle_path=bundle_path,
            expected_bundle_sha256=expected_bundle_sha256,
            base_sha=base_sha,
            branch=head_branch,
            ticket_paths=ticket_paths,
            factory_allowed_paths=factory_allowed_paths,
            policy=policy,
        )
        if not checked.passed:
            if list(checked.reasons) == [ZERO_COMMITS_REASON]:
                return PublishOutcome(status="no_changes")
            return PublishOutcome(
                status="needs_human",
                reasons=tuple(r[:_MAX_REASON_CHARS] for r in checked.reasons),
            )
        if not self.github_connected():
            return _needs_human(GITHUB_NOT_CONNECTED_REASON)

        # A chat ticket's number (#221) names no GitHub issue, so it closes none
        trailer = (
            f"CoDAF-Run: {run_id}"
            if is_chat_issue(issue_number)
            else f"Closes #{issue_number}\nCoDAF-Run: {run_id}"
        )
        try:
            commit_sha = await self._gh.push_changes_via_git_data_api(
                repo=repo,
                base_sha=base_sha,
                branch=head_branch,
                commit_message=f"{pr_title}\n\n{trailer}",
                changes=checked.file_changes,
            )
            pr = await self._gh.ensure_pull_request(
                repo=repo,
                head_branch=head_branch,
                base_branch=base_branch,
                title=pr_title,
                body=f"{pr_summary}\n\n{trailer}\n",
            )
        except SignedCommitRequiredError as exc:
            return _needs_human(
                f"Repository requires signed commits; Git Data API push rejected: {exc}"
            )
        except GitHubAuthError:
            return _needs_human(GITHUB_NOT_CONNECTED_REASON)
        except GitHubRateLimitError:
            return _needs_human("GitHub rate limit reached while opening the pull request; retry")
        except GitHubAPIError as exc:
            return _needs_human(_github_refused(exc, repo=repo, base_branch=base_branch))
        except GitHubTransportError as exc:
            return _needs_human(f"Could not reach GitHub to open the pull request ({exc})")

        return PublishOutcome(
            status="in_review",
            pr_number=int(pr["number"]),
            pr_url=str(pr["url"]),
            commit_sha=str(commit_sha) if isinstance(commit_sha, str) else None,
            worker_head=checked.head_sha,
            matters=tuple(matters_for(checked.file_changes, blocked=blocked)),
        )

    async def push_update(
        self,
        *,
        repo: str,
        base_branch: str,
        base_sha: str,
        branch: str,
        issue_number: int,
        run_id: str,
        pr_title: str,
        bundle_path: Path,
        expected_bundle_sha256: str,
        ticket_paths: list[str],
        factory_allowed_paths: list[str],
        state: ChatPushState,
        blocked: int = 0,
        origin_bare_path: Path | None = None,
        policy: BundleCheckPolicy | None = None,
    ) -> PushOutcome:
        """Push an open chat's update (see the module doc). ``branch`` is the worker's own
        branch in the bundle; ``blocked`` the guardrail blocks since the last update."""
        repo = owner_name(repo)
        if origin_bare_path is None:
            try:
                origin_bare_path = await self._origin_for(repo, base_sha)
            except Exception as exc:  # noqa: BLE001 - the reason is recorded, never raised
                return _held(f"Could not fetch {repo} to check the update: {exc}", retry=True)
        since = tuple(
            s for s in (state.pushed_worker_head, state.tree_base_worker_head) if s is not None
        )
        checked = await self._checker.check_bundle_async(
            origin_bare_path=origin_bare_path,
            bundle_path=bundle_path,
            expected_bundle_sha256=expected_bundle_sha256,
            base_sha=base_sha,
            branch=branch,
            ticket_paths=ticket_paths,
            factory_allowed_paths=factory_allowed_paths,
            policy=policy,
            since=since,
        )
        if not checked.passed:
            if list(checked.reasons) == [ZERO_COMMITS_REASON]:
                return PushOutcome("no_changes")
            return PushOutcome("rejected", tuple(r[:_MAX_REASON_CHARS] for r in checked.reasons))
        head = checked.head_sha
        if head is None or head == state.pushed_worker_head:
            return PushOutcome("no_changes")
        own = checked.changes_since.get(state.pushed_worker_head or base_sha)
        matters = tuple(
            matters_for(own if own is not None else checked.file_changes, blocked=blocked)
        )
        if not self.github_connected():
            return _held(RECONNECT_GITHUB_REASON, retry=True, matters=matters)
        try:
            out = await self._push_update(
                repo=repo, base_branch=base_branch, base_sha=base_sha, branch=branch,
                issue_number=issue_number, run_id=run_id, pr_title=pr_title, state=state,
                checked=checked, head=head,
            )
        except SignedCommitRequiredError as exc:
            out = _held(f"Repository requires signed commits; push rejected: {exc}", retry=False)
        except GitHubAuthError:
            out = _held(RECONNECT_GITHUB_REASON, retry=True)
        except GitHubRateLimitError:
            out = _held("GitHub rate limit reached while updating the PR; retrying", retry=True)
        except GitHubAPIError as exc:
            if exc.status_code == 422 and "fast forward" in exc.message.lower():
                out = _held(PR_CHANGED_REASON, retry=False)  # it moved under the push
            else:
                out = _held(_github_refused(exc, repo=repo, base_branch=base_branch),
                            retry=False)
        except GitHubTransportError as exc:
            out = _held(f"Could not reach GitHub to update the PR ({exc})", retry=True)
        return PushOutcome(out.status, out.reasons, out.state, matters, out.retry)

    async def _push_update(
        self,
        *,
        repo: str,
        base_branch: str,
        base_sha: str,
        branch: str,
        issue_number: int,
        run_id: str,
        pr_title: str,
        state: ChatPushState,
        checked: BundleCheckResult,
        head: str,
    ) -> PushOutcome:
        trailer = (
            f"CoDAF-Run: {run_id}"
            if is_chat_issue(issue_number)
            else f"Closes #{issue_number}\nCoDAF-Run: {run_id}"
        )
        message = f"{pr_title}\n\n{trailer}"
        if state.pr_number is None:
            # "No changes" first: the first push with changes opens the PR, as a first publish.
            # A branch already there is this run's own earlier push whose PR did not open
            remote = await self._gh.branch_head(repo, state.head_branch)
            if remote is not None and not await self._builds_on(repo, run_id, remote, checked):
                return _held(PR_CHANGED_REASON, retry=False)
            commit = await self._gh.push_changes_via_git_data_api(
                repo=repo, base_sha=base_sha, branch=state.head_branch,
                commit_message=message, changes=checked.file_changes, parent_sha=remote,
            )
            pr = await self._gh.ensure_pull_request(
                repo=repo, head_branch=state.head_branch, base_branch=base_branch,
                title=pr_title,
                body=f"Automated CoDAF delivery from the run's chat.\n\n{trailer}\n",
            )
            return PushOutcome("opened", state=state._replace(
                pr_number=int(pr["number"]), pr_url=str(pr["url"]), pushed_head=commit,
                pushed_worker_head=head,
            ))
        pr_state = await self._gh.pull_request_state(repo, state.pr_number)
        if pr_state == "closed":
            return PushOutcome("stopped", (PR_CLOSED_REASON,))
        if pr_state == "merged":
            return await self._follow_up(
                repo=repo, base_branch=base_branch, branch=branch, run_id=run_id,
                pr_title=pr_title, state=state, checked=checked, head=head,
            )
        remote = await self._gh.branch_head(repo, state.head_branch)
        if remote is None or (
            remote != state.pushed_head
            and not await self._builds_on(repo, run_id, remote, checked)
        ):
            return _held(PR_CHANGED_REASON, retry=False)
        changes = checked.changes_since.get(state.tree_base_worker_head)
        if changes is None:
            return _held(HISTORY_REWRITTEN_REASON, retry=False)
        if state.tree_base_worker_head != base_sha:  # a follow-up PR: on the default branch
            undone = await self._undoes(repo, state.tree_base_sha, base_branch, changes)
            if undone is not None:
                return undone
        commit = await self._gh.push_changes_via_git_data_api(
            repo=repo, base_sha=state.tree_base_sha, branch=state.head_branch,
            commit_message=message, changes=changes, parent_sha=remote,
        )
        return PushOutcome(
            "pushed", state=state._replace(pushed_head=commit, pushed_worker_head=head)
        )

    async def _builds_on(
        self, repo: str, run_id: str, remote: str, checked: BundleCheckResult
    ) -> bool:
        """A push may build on ``remote``: the worker's history holds it (it pulled GitHub's
        change in), or it is this run's own push the app has no record of (the push landed,
        then opening the PR or recording it failed). Anyone else's commit is never built on."""
        if remote in checked.commits:
            return True
        message = await self._gh.commit_message(repo, remote)
        return f"CoDAF-Run: {run_id}" in message.splitlines()

    async def _undoes(
        self, repo: str, default_head: str, base_branch: str, changes: list[FileChange]
    ) -> PushOutcome | None:
        """A held outcome when a follow-up's change would undo a change on the default branch:
        every changed path must still hold, at ``default_head``, its blob at the merged head."""
        if len(changes) > FOLLOW_UP_MAX_PATHS:
            return _held(
                f"The follow-up changes more than {FOLLOW_UP_MAX_PATHS} files, too many to"
                " check against the default branch. Start a new run for them.",
                retry=False,
            )
        for change in changes:
            if await self._gh.blob_sha_at(repo, default_head, change.path) != change.old_sha:
                return _held(
                    f"{change.path} changed on {base_branch} after the PR merged, so a follow-up"
                    " PR would undo that change. Start a new run for more changes.",
                    retry=False,
                )
        return None

    async def _follow_up(
        self,
        *,
        repo: str,
        base_branch: str,
        branch: str,
        run_id: str,
        pr_title: str,
        state: ChatPushState,
        checked: BundleCheckResult,
        head: str,
    ) -> PushOutcome:
        """The PR merged while the chat was open: a new PR from a fresh branch on the default
        branch's head, with only what changed since the merged push. A path the default branch
        changed since would be undone by it, so that holds the push instead."""
        merged = state.pushed_worker_head
        delta: list[FileChange] | None = (
            checked.changes_since.get(merged) if merged is not None else None
        )
        if delta is None:
            return _held(HISTORY_REWRITTEN_REASON, retry=False)
        if not delta:
            return PushOutcome("no_changes")
        main = await self._gh.branch_head(repo, base_branch)
        if main is None:
            return _held(f"The default branch {base_branch} is gone on GitHub.", retry=False)
        undone = await self._undoes(repo, main, base_branch, delta)
        if undone is not None:
            return undone
        number = state.follow_ups + 1
        new_branch = f"{branch}-{number + 1}"
        trailer = f"CoDAF-Run: {run_id}"
        # A branch already there is this run's own follow-up push whose PR did not open
        existing = await self._gh.branch_head(repo, new_branch)
        if existing is not None and not await self._builds_on(repo, run_id, existing, checked):
            return _held(f"The branch {new_branch} already exists on GitHub.", retry=False)
        commit = await self._gh.push_changes_via_git_data_api(
            repo=repo, base_sha=main, branch=new_branch,
            commit_message=f"{pr_title} (follow-up)\n\n{trailer}", changes=delta,
            parent_sha=existing,
        )
        pr = await self._gh.ensure_pull_request(
            repo=repo, head_branch=new_branch, base_branch=base_branch,
            title=f"{pr_title} (follow-up {number})",
            body=(
                f"Follow-up to #{state.pr_number}: changes made in the run's chat after it"
                f" merged.\n\n{trailer}\n"
            ),
        )
        return PushOutcome("follow_up", state=ChatPushState(
            head_branch=new_branch, pr_number=int(pr["number"]), pr_url=str(pr["url"]),
            pushed_head=commit, pushed_worker_head=head, tree_base_sha=main,
            tree_base_worker_head=merged, follow_ups=number,
        ))
