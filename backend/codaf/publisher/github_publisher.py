"""Idempotent in-process GitHubPublisher pairing BundleChecker with GitHubClient Git Data API."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from codaf.github.client import GitHubClient, SignedCommitRequiredError
from codaf.publisher.bundle_checker import BundleChecker, BundleCheckPolicy


@dataclass(frozen=True, slots=True)
class PublishOutcome:
    status: str  # "in_review" | "needs_human"
    pr_number: int | None = None
    pr_url: str | None = None
    reasons: tuple[str, ...] = ()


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
        origin_bare_path: Path,
        bundle_path: Path,
        expected_bundle_sha256: str,
        ticket_paths: list[str],
        factory_allowed_paths: list[str],
        policy: BundleCheckPolicy | None = None,
    ) -> PublishOutcome:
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
            return PublishOutcome(status="needs_human", reasons=tuple(checked.reasons))

        try:
            await self._gh.push_changes_via_git_data_api(
                repo=repo,
                base_sha=base_sha,
                branch=head_branch,
                commit_message=f"{pr_title}\n\nCloses #{issue_number}\nCoDAF-Run: {run_id}",
                changes=checked.file_changes,
            )
            pr = await self._gh.ensure_pull_request(
                repo=repo,
                head_branch=head_branch,
                base_branch=base_branch,
                title=pr_title,
                body=f"{pr_summary}\n\nCloses #{issue_number}\nCoDAF-Run: {run_id}\n",
            )
        except SignedCommitRequiredError as exc:
            return PublishOutcome(
                status="needs_human",
                reasons=(f"Repository requires signed commits; Git Data API push rejected: {exc}",),
            )

        return PublishOutcome(
            status="in_review",
            pr_number=int(pr["number"]),
            pr_url=str(pr["url"]),
        )
