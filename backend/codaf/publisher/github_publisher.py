"""Idempotent in-process GitHubPublisher pairing BundleChecker with GitHubClient Git Data API.

Outcomes (#145): ``in_review`` (PR opened), ``no_changes`` (the bundle holds no commits above
``base_sha``: nothing to publish), or ``needs_human`` with plain, token-free reasons. Every
GitHub failure becomes a reason instead of an exception, so the worker records why.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from codaf.db.repos import is_chat_issue
from codaf.github.client import GitHubClient, SignedCommitRequiredError
from codaf.github.errors import GitHubAPIError, GitHubRateLimitError, GitHubTransportError
from codaf.github.public_repo import owner_name
from codaf.github.vault import GitHubAuthError
from codaf.publisher.bundle_checker import BundleChecker, BundleCheckPolicy

ZERO_COMMITS_REASON = "Bundle contains zero commits above base_sha"
GITHUB_NOT_CONNECTED_REASON = (
    "GitHub is not connected, so the pull request was not opened. Connect GitHub in Settings, "
    "then retry the run."
)
_MAX_REASON_CHARS = 500


@dataclass(frozen=True, slots=True)
class PublishOutcome:
    status: str  # "in_review" | "no_changes" | "needs_human"
    pr_number: int | None = None
    pr_url: str | None = None
    reasons: tuple[str, ...] = ()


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
            await self._gh.push_changes_via_git_data_api(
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
        )
