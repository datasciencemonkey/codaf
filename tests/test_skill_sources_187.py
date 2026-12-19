"""TDD (#187): add-skill sources: a GitHub URL (in-process tarball fetch) and a UC skill name."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from codaf.skills.bundle import SkillBundleError, validate_bundle
from codaf.skills.publish import publish_bundle
from codaf.skills.sources import (
    MAX_TARBALL_BYTES,
    fetch_github_skill,
    fetch_uc_skill,
    parse_github_url,
)
from codaf.skills.uc import UcSkillsClient
from skills_support import TOKEN, FakeUc
from test_skill_bundle_187 import GOOD_MD, _tarball


def test_github_urls_parse_to_owner_repo_ref_and_folder() -> None:
    assert parse_github_url("https://github.com/acme/skills") == ("acme", "skills", "HEAD", "")
    assert parse_github_url("https://github.com/acme/skills.git/") == (
        "acme", "skills", "HEAD", "")
    assert parse_github_url("https://github.com/acme/skills/tree/v1.2/skills/pf-hello") == (
        "acme", "skills", "v1.2", "skills/pf-hello")


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/acme/skills",
        "https://user:pw@github.com/acme/skills",
        "https://token@github.com/acme/skills",
        "https://gitlab.com/acme/skills",
        "https://github.com:8443/acme/skills",
        "https://github.com.evil.example/acme/skills",
        "https://github.com/acme/skills?ref=main",
        "https://github.com/acme/skills#main",
        "https://github.com/acme/skills/tree/main/../../etc",
        "https://github.com/acme/skills/blob/main/SKILL.md",
        "git@github.com:acme/skills.git",
        "file:///etc/passwd",
    ],
)
def test_github_url_refuses_anything_but_plain_public_https(url: str) -> None:
    with pytest.raises(SkillBundleError):
        parse_github_url(url)


def _codeload(body: bytes, status: int = 200, seen: list[httpx.Request] | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if status in (301, 302):
            return httpx.Response(status, headers={"location": "https://evil.example/x"})
        return httpx.Response(status, content=body)

    return httpx.MockTransport(handle)


async def test_github_fetch_is_anonymous_https_and_leaves_no_files(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    tarball = _tarball([("skills-abc/pf/SKILL.md", GOOD_MD)]).getvalue()
    bundle = await fetch_github_skill(
        "https://github.com/acme/skills/tree/main/pf",
        transport=_codeload(tarball, seen=seen),
        tmp_parent=tmp_path,
    )
    assert bundle.name == "pf-hello"
    [req] = seen
    assert str(req.url) == "https://codeload.github.com/acme/skills/tar.gz/main"
    assert "authorization" not in req.headers and "cookie" not in req.headers
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("body", "status", "message"),
    [
        (b"", 302, "HTTP 302"),
        (b"", 404, "HTTP 404"),
        (b"x" * (MAX_TARBALL_BYTES + 1), 200, "too large"),
    ],
    # Explicit ids: a bytes value becomes the test id, and a 32 MiB one hung `pytest -v` in CI
    ids=["redirect", "not-found", "oversized"],
)
async def test_github_fetch_refuses_redirects_errors_and_oversized_archives(
    tmp_path: Path, body: bytes, status: int, message: str
) -> None:
    with pytest.raises(SkillBundleError, match=message):
        await fetch_github_skill(
            "https://github.com/acme/skills",
            transport=_codeload(body, status),
            tmp_parent=tmp_path,
        )
    assert list(tmp_path.iterdir()) == []


async def test_uc_source_copies_a_published_skill_bundle() -> None:
    fake = FakeUc()
    fake.schemas.add("team.shared")

    async def token() -> str:
        return TOKEN

    client = UcSkillsClient(
        workspace_host="https://ws.example", token_source=token, transport=fake.transport()
    )
    original = validate_bundle({"SKILL.md": GOOD_MD, "ref/a.md": b"a\n"})
    await publish_bundle(client, catalog="team", schema="shared", skill_id="pf-hello",
                         bundle=original)
    copied = await fetch_uc_skill(client, "team.shared.pf-hello")
    assert copied.files == original.files
    for bad in ("team.shared", "team.shared.pf.x", "team/../x.y.z", ""):
        with pytest.raises(SkillBundleError):
            await fetch_uc_skill(client, bad)
