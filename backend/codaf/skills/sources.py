"""Where an added skill comes from (issue #187): a GitHub URL or another UC skill.

**GitHub URL.** Fetched in process with ``httpx`` from ``codeload.github.com`` (GitHub's
tarball host): https only, a fixed host, no credentials (the URL may not carry a user or
password and no ``Authorization``/cookie header is sent), redirects never followed, the
download capped at ``MAX_TARBALL_BYTES`` and streamed into a fresh 0700 temp dir that is
always removed. Nothing is cloned, checked out or executed: the tarball is read as a stream by
``bundle_from_tarball``. Accepted forms: ``https://github.com/<owner>/<repo>[.git]`` (default
branch) and ``https://github.com/<owner>/<repo>/tree/<ref>/<folder>`` (``ref`` is one path
segment: a branch, tag or commit without ``/``).

**UC name.** ``<catalog>.<schema>.<skill>``: the bundle files are read through the Files API
with the secure-code credential (``UcSkillsClient``), each capped, and validated the same way.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from codaf.skills.bundle import (
    MAX_FILES,
    SkillBundle,
    SkillBundleError,
    bundle_from_tarball,
    check_path,
    validate_bundle,
)
from codaf.skills.uc import UC_NAME_PART, UcSkillsClient, UcSkillsError

MAX_TARBALL_BYTES = 32 * 1024 * 1024
CODELOAD = "https://codeload.github.com"
_GH_NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_GH_REF = re.compile(r"[A-Za-z0-9_.-]{1,200}")
_TIMEOUT = httpx.Timeout(60.0, connect=10.0)


def parse_github_url(url: str) -> tuple[str, str, str, str]:
    """``(owner, repo, ref, folder)`` from a plain public GitHub https URL."""
    bad = SkillBundleError(
        "use a public https://github.com/<owner>/<repo> or .../tree/<ref>/<folder> URL"
    )
    if not isinstance(url, str) or len(url) > 500:
        raise bad
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise bad from None
    if (
        parts.scheme != "https"
        or parts.netloc.lower() != "github.com"
        or parts.username is not None
        or port is not None
        or parts.query
        or parts.fragment
    ):
        raise bad
    segs = [s for s in parts.path.split("/") if s]
    if len(segs) < 2:
        raise bad
    owner, repo = segs[0], segs[1].removesuffix(".git")
    if not (_GH_NAME.fullmatch(owner) and _GH_NAME.fullmatch(repo)) or {owner, repo} & {".", ".."}:
        raise bad
    if len(segs) == 2:
        return owner, repo, "HEAD", ""
    if segs[2] != "tree" or len(segs) < 4:
        raise bad
    ref = segs[3]
    if not _GH_REF.fullmatch(ref) or ref in {".", ".."}:
        raise bad
    folder = "/".join(segs[4:])
    if folder:
        check_path(folder)
    return owner, repo, ref, folder


async def fetch_github_skill(
    url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    tmp_parent: Path | None = None,
) -> SkillBundle:
    owner, repo, ref, folder = parse_github_url(url)
    work = Path(tempfile.mkdtemp(prefix="pf-skill-git-", dir=tmp_parent))  # 0700, fresh
    try:
        archive = work / "repo.tar.gz"
        async with httpx.AsyncClient(
            transport=transport, timeout=_TIMEOUT, follow_redirects=False, trust_env=False
        ) as client, client.stream(
            "GET", f"{CODELOAD}/{owner}/{repo}/tar.gz/{ref}",
            headers={"Accept": "application/x-gzip", "User-Agent": "PartyFact-skill-fetch"},
        ) as resp:
            if resp.status_code != 200:
                raise SkillBundleError(
                    f"GitHub returned HTTP {resp.status_code} for that repository"
                )
            size = 0
            with archive.open("xb") as out:
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_TARBALL_BYTES:
                        raise SkillBundleError("the repository archive is too large")
                    out.write(chunk)
        with archive.open("rb") as fh:
            return bundle_from_tarball(fh, folder)
    except httpx.HTTPError as exc:
        raise SkillBundleError(f"could not reach GitHub ({type(exc).__name__})") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def parse_uc_skill_name(full_name: str) -> tuple[str, str, str]:
    parts = (full_name or "").strip().split(".")
    if len(parts) != 3 or not all(UC_NAME_PART.fullmatch(p) for p in parts):
        raise SkillBundleError("use a Unity Catalog skill name: <catalog>.<schema>.<skill>")
    return parts[0], parts[1], parts[2]


async def fetch_uc_skill(client: UcSkillsClient, full_name: str) -> SkillBundle:
    catalog, schema, skill = parse_uc_skill_name(full_name)
    try:
        paths = await client.list_files(catalog, schema, skill)
        if len(paths) > MAX_FILES:
            raise SkillBundleError(f"a skill may have at most {MAX_FILES} files")
        files = {}
        for rel in paths:
            check_path(rel)
            files[rel] = await client.download_file(catalog, schema, skill, rel)
    except UcSkillsError as exc:
        raise SkillBundleError(f"could not read that skill ({exc})") from None
    return validate_bundle(files)
