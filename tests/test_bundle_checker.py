"""TDD tests for hardened zero-trust bare-repo BundleChecker against real git bundles."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

from codaf.publisher.bundle_checker import BundleChecker, BundleCheckPolicy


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
            "GIT_AUTHOR_NAME": "Test Dev",
            "GIT_AUTHOR_EMAIL": "dev@example.com",
            "GIT_COMMITTER_NAME": "Test Dev",
            "GIT_COMMITTER_EMAIL": "dev@example.com",
        },
    )
    return res.stdout.strip()


def _init_repo_and_base(tmp_path: Path) -> tuple[Path, Path, str]:
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")

    work = tmp_path / "work"
    _git(tmp_path, "clone", str(bare), str(work))
    (work / "src").mkdir()
    (work / "src" / "app.py").write_text("x = 1\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "push", "-u", "origin", "main")
    base_sha = _git(work, "rev-parse", "HEAD")
    return bare, work, base_sha


def _make_bundle(work: Path, base_sha: str, branch: str, out_bundle: Path) -> str:
    _git(work, "bundle", "create", str(out_bundle), f"{base_sha}..{branch}")
    return hashlib.sha256(out_bundle.read_bytes()).hexdigest()


def test_bundle_checker_passes_clean_change_and_extracts_file_changes(tmp_path: Path) -> None:
    bare, work, base_sha = _init_repo_and_base(tmp_path)
    _git(work, "checkout", "-b", "codaf/1-clean")
    (work / "src" / "app.py").write_text("x = 2\n")
    (work / "src" / "new.py").write_text("y = 3\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "feat: clean edit")

    bundle = tmp_path / "result.bundle"
    sha = _make_bundle(work, base_sha, "codaf/1-clean", bundle)

    checker = BundleChecker()
    result = checker.check_bundle(
        origin_bare_path=bare,
        bundle_path=bundle,
        expected_bundle_sha256=sha,
        base_sha=base_sha,
        branch="codaf/1-clean",
        ticket_paths=["src/**"],
        factory_allowed_paths=["src/**"],
        policy=BundleCheckPolicy(),
    )
    assert result.passed is True, result.reasons
    changed_paths = {c.path for c in result.file_changes}
    assert changed_paths == {"src/app.py", "src/new.py"}


def test_bundle_checker_blocks_workflow_codeowners_symlink_lfs_out_of_scope_and_mid_history_secret(
    tmp_path: Path,
) -> None:
    bare, work, base_sha = _init_repo_and_base(tmp_path)
    checker = BundleChecker()

    # 1. Case-insensitive .GitHub/** & CODEOWNERS denied
    _git(work, "checkout", "-b", "codaf/2-ci", base_sha)
    (work / ".GitHub" / "workflows").mkdir(parents=True)
    (work / ".GitHub" / "workflows" / "pwn.yml").write_text("name: bad\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "try workflow")
    b1 = tmp_path / "b1.bundle"
    s1 = _make_bundle(work, base_sha, "codaf/2-ci", b1)
    r1 = checker.check_bundle(
        origin_bare_path=bare,
        bundle_path=b1,
        expected_bundle_sha256=s1,
        base_sha=base_sha,
        branch="codaf/2-ci",
        ticket_paths=["**"],
        factory_allowed_paths=["**"],
    )
    assert r1.passed is False
    assert any("denied" in m.lower() for m in r1.reasons)

    # 2. Symlink (mode 120000) denied
    _git(work, "checkout", "-b", "codaf/3-sym", base_sha)
    (work / "src" / "link.py").symlink_to("/etc/passwd")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "add symlink")
    b2 = tmp_path / "b2.bundle"
    s2 = _make_bundle(work, base_sha, "codaf/3-sym", b2)
    r2 = checker.check_bundle(
        origin_bare_path=bare,
        bundle_path=b2,
        expected_bundle_sha256=s2,
        base_sha=base_sha,
        branch="codaf/3-sym",
        ticket_paths=["src/**"],
        factory_allowed_paths=["src/**"],
    )
    assert r2.passed is False
    assert any("symlink" in m.lower() for m in r2.reasons)

    # 3. Git LFS pointer denied
    _git(work, "checkout", "-b", "codaf/4-lfs", base_sha)
    (work / "src" / "weights.bin").write_text(
        "version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 100\n"
    )
    _git(work, "add", ".")
    _git(work, "commit", "-m", "add lfs")
    b3 = tmp_path / "b3.bundle"
    s3 = _make_bundle(work, base_sha, "codaf/4-lfs", b3)
    r3 = checker.check_bundle(
        origin_bare_path=bare,
        bundle_path=b3,
        expected_bundle_sha256=s3,
        base_sha=base_sha,
        branch="codaf/4-lfs",
        ticket_paths=["src/**"],
        factory_allowed_paths=["src/**"],
    )
    assert r3.passed is False
    assert any("lfs" in m.lower() for m in r3.reasons)

    # 4. Mid-history secret (committed then removed in commit 2!) MUST still be caught!
    _git(work, "checkout", "-b", "codaf/5-secret", base_sha)
    fake_tok = "dapi" + "0123456789abcdef0123456789abcdef"
    (work / "src" / "app.py").write_text(f'TOKEN = "{fake_tok}"\n')
    _git(work, "add", ".")
    _git(work, "commit", "-m", "oops secret")
    (work / "src" / "app.py").write_text("TOKEN = ''\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "remove secret")
    b4 = tmp_path / "b4.bundle"
    s4 = _make_bundle(work, base_sha, "codaf/5-secret", b4)
    r4 = checker.check_bundle(
        origin_bare_path=bare,
        bundle_path=b4,
        expected_bundle_sha256=s4,
        base_sha=base_sha,
        branch="codaf/5-secret",
        ticket_paths=["src/**"],
        factory_allowed_paths=["src/**"],
    )
    assert r4.passed is False
    assert any("secret" in m.lower() for m in r4.reasons)

    # 5. Out-of-scope path (not in ticket_paths ∩ factory_allowed_paths) & sha256 mismatch denied
    _git(work, "checkout", "-b", "codaf/6-scope", base_sha)
    (work / "other.py").write_text("z = 1\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "touch outside ticket paths")
    b5 = tmp_path / "b5.bundle"
    s5 = _make_bundle(work, base_sha, "codaf/6-scope", b5)
    r5 = checker.check_bundle(
        origin_bare_path=bare,
        bundle_path=b5,
        expected_bundle_sha256=s5,
        base_sha=base_sha,
        branch="codaf/6-scope",
        ticket_paths=["src/**"],
        factory_allowed_paths=["**"],
    )
    assert r5.passed is False
    assert any("outside allowed" in m.lower() for m in r5.reasons)

    r_bad_sha = checker.check_bundle(
        origin_bare_path=bare,
        bundle_path=b5,
        expected_bundle_sha256="0" * 64,
        base_sha=base_sha,
        branch="codaf/6-scope",
        ticket_paths=["**"],
        factory_allowed_paths=["**"],
    )
    assert r_bad_sha.passed is False
    assert any("sha256" in m.lower() for m in r_bad_sha.reasons)
