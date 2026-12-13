"""Hardened zero-trust bare-repo BundleChecker (no checkout, fsck, every-commit secret scan)."""

from __future__ import annotations

import fnmatch
import hashlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from codaf.github.client import FileChange

# Case-insensitive denied path patterns (relative POSIX paths)
DENIED_PATH_PATTERNS: tuple[str, ...] = (
    ".github/**",
    ".github/*",
    "codeowners",
    "docs/codeowners",
    ".gitmodules",
    ".gitattributes",
    ".pre-commit-config.yaml",
    ".devcontainer/**",
    ".devcontainer/*",
    ".vscode/**",
    ".vscode/*",
    ".husky/**",
    ".husky/*",
)

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("databricks_pat", re.compile(r"\bdapi[0-9a-fA-F]{24,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_grained", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("openai_or_anthropic_key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}\b")),
)

LFS_POINTER_HEADER = b"version https://git-lfs.github.com/spec/v1"


@dataclass(frozen=True, slots=True)
class BundleCheckPolicy:
    max_file_bytes: int = 1_048_576  # 1 MB
    max_bundle_bytes: int = 20_971_520  # 20 MB (tuned by Spike S6)
    allow_executable_flips: bool = False


@dataclass(frozen=True, slots=True)
class BundleCheckResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)
    head_sha: str | None = None
    commits: list[str] = field(default_factory=list)
    touched_paths: list[str] = field(default_factory=list)
    file_changes: list[FileChange] = field(default_factory=list)


def _strip_leading_rel_prefix(p: str) -> str:
    cleaned = p.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _path_matches_any(rel_path: str, patterns: list[str] | tuple[str, ...], *, ci: bool) -> bool:
    candidate = _strip_leading_rel_prefix(rel_path)
    if ci:
        candidate = candidate.lower()
    for raw in patterns:
        pat = _strip_leading_rel_prefix(raw)
        if pat.endswith("/"):
            pat += "**"
        pat = pat.lower() if ci else pat
        if pat in {"**", "*"} or fnmatch.fnmatch(candidate, pat):
            return True
        if pat.endswith("/**"):
            prefix = pat[:-3].rstrip("/")
            if candidate == prefix or candidate.startswith(prefix + "/"):
                return True
    return False


def _run_hardened_git(cwd: Path, temp_home: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    git_bin = shutil.which("git") or "/usr/bin/git"
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(temp_home),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    return subprocess.run(  # noqa: S603
        [
            git_bin,
            "-c",
            "transfer.fsckObjects=true",
            "-c",
            "fetch.fsckObjects=true",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=cwd,
        env=env,
        capture_output=True,
        check=False,
    )


class BundleChecker:
    """Validates an untrusted git bundle inside an isolated bare quarantine repository."""

    def check_bundle(
        self,
        *,
        origin_bare_path: Path,
        bundle_path: Path,
        expected_bundle_sha256: str,
        base_sha: str,
        branch: str,
        ticket_paths: list[str],
        factory_allowed_paths: list[str],
        policy: BundleCheckPolicy | None = None,
    ) -> BundleCheckResult:
        cfg = policy or BundleCheckPolicy()
        reasons: list[str] = []

        if not bundle_path.exists():
            return BundleCheckResult(False, [f"Bundle missing: {bundle_path}"])

        raw_bundle = bundle_path.read_bytes()
        if len(raw_bundle) > cfg.max_bundle_bytes:
            return BundleCheckResult(
                False,
                [f"Bundle size {len(raw_bundle)} exceeds max_bundle_bytes {cfg.max_bundle_bytes}"],
            )

        actual_sha = hashlib.sha256(raw_bundle).hexdigest()
        if actual_sha.lower() != expected_bundle_sha256.strip().lower():
            return BundleCheckResult(
                False,
                [f"Bundle sha256 mismatch: expected {expected_bundle_sha256}, got {actual_sha}"],
            )

        quarantine_root = Path(tempfile.mkdtemp(prefix="codaf_quarantine_"))
        try:
            temp_home = quarantine_root / "home"
            temp_home.mkdir(mode=0o700)
            bare_q = quarantine_root / "repo.git"

            # Clone into a BARE quarantine repo (zero working-tree checkout!)
            clone = _run_hardened_git(
                quarantine_root, temp_home, "clone", "--bare", str(origin_bare_path), str(bare_q)
            )
            if clone.returncode != 0:
                return BundleCheckResult(
                    False,
                    [f"Quarantine bare clone failed: {clone.stderr.decode(errors='replace')}"],
                )

            # Inspect bundle header prerequisites before fetching
            verify = _run_hardened_git(bare_q, temp_home, "bundle", "verify", str(bundle_path))
            if verify.returncode != 0:
                return BundleCheckResult(
                    False,
                    [f"git bundle verify failed: {verify.stderr.decode(errors='replace')}"],
                )
            prereqs = self._parse_prerequisites(verify.stdout.decode(errors="replace"))
            if prereqs and base_sha not in prereqs:
                reasons.append(
                    f"Bundle prerequisites {prereqs} do not match expected base_sha {base_sha}"
                )

            fetch = _run_hardened_git(
                bare_q,
                temp_home,
                "fetch",
                str(bundle_path),
                f"refs/heads/{branch}:refs/quarantine/head",
            )
            if fetch.returncode != 0:
                return BundleCheckResult(
                    False,
                    [f"Hardened bundle fetch failed: {fetch.stderr.decode(errors='replace')}"],
                )

            head_proc = _run_hardened_git(bare_q, temp_home, "rev-parse", "refs/quarantine/head")
            if head_proc.returncode != 0:
                return BundleCheckResult(False, ["Unable to resolve fetched bundle head"])
            head_sha = head_proc.stdout.decode().strip()

            # Verify strict ancestry from base_sha
            anc = _run_hardened_git(
                bare_q, temp_home, "merge-base", "--is-ancestor", base_sha, head_sha
            )
            if anc.returncode != 0:
                reasons.append(f"Bundle head {head_sha} does not descend from base_sha {base_sha}")

            rev_list = _run_hardened_git(bare_q, temp_home, "rev-list", f"{base_sha}..{head_sha}")
            commits = [c for c in rev_list.stdout.decode().splitlines() if c.strip()]
            if not commits:
                reasons.append("Bundle contains zero commits above base_sha")

            touched_set: set[str] = set()
            for commit in commits:
                self._inspect_commit(
                    bare_q,
                    temp_home,
                    commit=commit,
                    ticket_paths=ticket_paths,
                    factory_allowed_paths=factory_allowed_paths,
                    policy=cfg,
                    reasons=reasons,
                    touched_set=touched_set,
                )

            if reasons:
                return BundleCheckResult(
                    False,
                    reasons=reasons,
                    head_sha=head_sha,
                    commits=commits,
                    touched_paths=sorted(touched_set),
                )

            file_changes = self._extract_final_changes(bare_q, temp_home, base_sha, head_sha)
            return BundleCheckResult(
                True,
                reasons=[],
                head_sha=head_sha,
                commits=commits,
                touched_paths=sorted(touched_set),
                file_changes=file_changes,
            )
        finally:
            shutil.rmtree(quarantine_root, ignore_errors=True)

    @staticmethod
    def _parse_prerequisites(verify_stdout: str) -> list[str]:
        prereqs: list[str] = []
        in_prereq = False
        for line in verify_stdout.splitlines():
            if "requires these" in line.lower():
                in_prereq = True
                continue
            if in_prereq:
                m = re.match(r"^([0-9a-f]{40})\b", line.strip())
                if m:
                    prereqs.append(m.group(1))
        return prereqs

    def _inspect_commit(
        self,
        bare_q: Path,
        temp_home: Path,
        *,
        commit: str,
        ticket_paths: list[str],
        factory_allowed_paths: list[str],
        policy: BundleCheckPolicy,
        reasons: list[str],
        touched_set: set[str],
    ) -> None:
        raw_dt = _run_hardened_git(
            bare_q, temp_home, "diff-tree", "--no-commit-id", "-r", "--raw", "-z", commit
        )
        tokens = raw_dt.stdout.split(b"\x00")
        idx = 0
        while idx < len(tokens):
            meta = tokens[idx].decode("utf-8", errors="replace").strip()
            idx += 1
            if not meta.startswith(":"):
                continue
            parts = meta[1:].split()
            old_mode, new_mode, _old_sha, new_sha, status = parts[:5]
            path = tokens[idx].decode("utf-8", errors="replace") if idx < len(tokens) else ""
            idx += 1
            if status.startswith(("R", "C")) and idx < len(tokens):
                # Destination path follows source path for renames/copies
                dest_path = tokens[idx].decode("utf-8", errors="replace")
                idx += 1
                paths_to_check = [path, dest_path]
            else:
                paths_to_check = [path]

            for rel in paths_to_check:
                if not rel:
                    continue
                touched_set.add(rel)
                if _path_matches_any(rel, DENIED_PATH_PATTERNS, ci=True):
                    reasons.append(f"Commit {commit[:8]} touches denied path: {rel}")
                if not (
                    _path_matches_any(rel, ticket_paths, ci=False)
                    and _path_matches_any(rel, factory_allowed_paths, ci=False)
                ):
                    reasons.append(f"Commit {commit[:8]} touches path outside allowed scope: {rel}")

            if new_mode == "120000" or old_mode == "120000":
                reasons.append(f"Commit {commit[:8]} introduces/modifies symlink: {paths_to_check}")
            if new_mode == "160000" or old_mode == "160000":
                reasons.append(
                    f"Commit {commit[:8]} introduces/modifies submodule: {paths_to_check}"
                )
            if not policy.allow_executable_flips and old_mode == "100644" and new_mode == "100755":
                reasons.append(f"Commit {commit[:8]} flips executable mode: {paths_to_check}")

            # Check blob size & LFS pointer on non-deleted files
            if status != "D" and new_sha and new_sha != "0" * 40:
                blob = _run_hardened_git(bare_q, temp_home, "cat-file", "-p", new_sha).stdout
                if len(blob) > policy.max_file_bytes:
                    reasons.append(
                        f"Commit {commit[:8]} file {paths_to_check[-1]} exceeds max_file_bytes"
                    )
                if blob.startswith(LFS_POINTER_HEADER):
                    reasons.append(
                        f"Commit {commit[:8]} adds Git LFS pointer: {paths_to_check[-1]}"
                    )

        # Secret-scan the ENTIRE commit patch (catches secrets added & deleted in later commits!)
        patch = _run_hardened_git(bare_q, temp_home, "show", "--format=", commit).stdout.decode(
            "utf-8", errors="replace"
        )
        for line in patch.splitlines():
            if not line.startswith("+") or line.startswith("+++"):
                continue
            for secret_name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    reasons.append(f"Commit {commit[:8]} failed secret scan ({secret_name})")

    @staticmethod
    def _extract_final_changes(
        bare_q: Path,
        temp_home: Path,
        base_sha: str,
        head_sha: str,
    ) -> list[FileChange]:
        diff = _run_hardened_git(
            bare_q, temp_home, "diff-tree", "-r", "--raw", "-z", base_sha, head_sha
        )
        tokens = diff.stdout.split(b"\x00")
        changes: list[FileChange] = []
        idx = 0
        while idx < len(tokens):
            meta = tokens[idx].decode("utf-8", errors="replace").strip()
            idx += 1
            if not meta.startswith(":"):
                continue
            parts = meta[1:].split()
            _old_mode, new_mode, _old_sha, new_sha, status = parts[:5]
            path = tokens[idx].decode("utf-8", errors="replace") if idx < len(tokens) else ""
            idx += 1
            if status.startswith(("R", "C")) and idx < len(tokens):
                dest = tokens[idx].decode("utf-8", errors="replace")
                idx += 1
                if status.startswith("R"):
                    changes.append(FileChange(path=path, content=None))
                path = dest

            if status == "D":
                changes.append(FileChange(path=path, content=None))
            else:
                blob = _run_hardened_git(bare_q, temp_home, "cat-file", "-p", new_sha).stdout
                changes.append(FileChange(path=path, content=blob, mode=new_mode))
        return changes
