"""TDD (#221): one input. Repos come from chat (``dispatch_run(repo, intent)``), each run keeps
its own intent, and the proposal still goes intake → owner approval → 6-check Gate.

Real embedded Postgres; ``httpx.MockTransport`` stands in for GitHub. No live calls.
"""

from __future__ import annotations

import httpx
import pytest

from codaf.github.public_repo import PublicRepo, lookup_public_repo, repo_slug

REPO = "datasciencemonkey/partyfact-live-test"
_ADVERT = (
    b"001e# service=git-upload-pack\n0000015991be183606b76c93bbf64ff6cfb2c6cab144f190 HEAD\x00"
    b"multi_ack thin-pack symref=HEAD:refs/heads/trunk agent=git/github-g1\n"
)


def test_chat_repos_are_parsed_with_the_sandbox_clone_rules() -> None:
    assert repo_slug(f" https://github.com/{REPO}.git ") == REPO
    assert repo_slug(f"{REPO}.git") == REPO
    with pytest.raises(ValueError, match="only public GitHub repos"):
        repo_slug("https://gitlab.com/acme/x")


def _github(
    status: int, body: bytes = b"", content_type: str = "text/plain"
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/{REPO}.git/info/refs"
        assert request.url.params["service"] == "git-upload-pack"
        assert "authorization" not in request.headers  # anonymous: never a token
        return httpx.Response(status, content=body, headers={"content-type": content_type})

    return httpx.MockTransport(handler)


def _timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("slow", request=request)


@pytest.mark.parametrize(
    ("transport", "expected"),
    [
        (
            _github(200, _ADVERT, "application/x-git-upload-pack-advertisement"),
            PublicRepo("found", REPO, "trunk"),
        ),
        (_github(401, b"Repository not found."), PublicRepo("not_found", REPO)),
        (_github(503, b"unicorn"), PublicRepo("unavailable", REPO)),
        (_github(200, b"<html>", "text/html"), PublicRepo("unavailable", REPO)),
        (httpx.MockTransport(_timeout), PublicRepo("unavailable", REPO)),
    ],
)
async def test_the_repo_check_reads_githubs_anonymous_ref_advertisement(
    transport: httpx.MockTransport, expected: PublicRepo
) -> None:
    assert await lookup_public_repo(REPO, transport=transport) == expected
