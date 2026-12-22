"""Hardened zero-trust bare-repo BundleChecker (no checkout, fsck, every-commit secret scan)."""

from __future__ import annotations

import asyncio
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
    git_timeout_seconds: float = 30.0


@dataclass(frozen=True, slots=True)
class BundleCheckResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)
    head_sha: str | None = None
    commits: list[str] = field(default_factory=list)
    touched_paths: list[str] = field(default_factory=list)
    file_changes: list[FileChange] = field(default_factory=list)
    # #313: the changes from each asked ``since`` commit to the head, for those the head
    # descends from (an open chat's later push and its follow-up PR)
    changes_since: dict[str, list[FileChange]] = field(default_factory=dict)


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


def _run_hardened_git(
    cwd: Path,
    temp_home: Path,
    *args: str,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[bytes]:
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
        timeout=timeout,
    )


class BundleChecker:
    """Validates an untrusted git bundle inside an isolated bare quarantine repository."""

    async def check_bundle_async(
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
        since: tuple[str, ...] = (),
    ) -> BundleCheckResult:
        """Run check_bundle off the asyncio event loop."""
        return await asyncio.to_thread(
            self.check_bundle,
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
        since: tuple[str, ...] = (),
    ) -> BundleCheckResult:
        cfg = policy or BundleCheckPolicy()
        reasons: list[str] = []

        if not bundle_path.exists():
            return BundleCheckResult(False, [f"Bundle missing: {bundle_path}"])

        bundle_size = bundle_path.stat().st_size
        if bundle_size > cfg.max_bundle_bytes:
            return BundleCheckResult(
                False,
                [f"Bundle size {bundle_size} exceeds max_bundle_bytes {cfg.max_bundle_bytes}"],
            )

        raw_bundle = bundle_path.read_bytes()
        actual_sha = hashlib.sha256(raw_bundle).hexdigest()
        if actual_sha.lower() != expected_bundle_sha256.strip().lower():
            return BundleCheckResult(
                False,
                [f"Bundle sha256 mismatch: expected {expected_bundle_sha256}, got {actual_sha}"],
            )

        quarantine_root = Path(tempfile.mkdtemp(prefix="codaf_quarantine_"))
        try:
            return self._check_in_quarantine(
                quarantine_root=quarantine_root,
                origin_bare_path=origin_bare_path,
                bundle_path=bundle_path,
                raw_bundle=raw_bundle,
                base_sha=base_sha.strip().lower(),
                branch=branch,
                ticket_paths=ticket_paths,
                factory_allowed_paths=factory_allowed_paths,
                cfg=cfg,
                reasons=reasons,
                since=since,
            )
        except subprocess.TimeoutExpired as exc:
            return BundleCheckResult(
                False,
                [f"Hardened git command timed out after {exc.timeout}s"],
            )
        finally:
            shutil.rmtree(quarantine_root, ignore_errors=True)

    def _check_in_quarantine(
        self,
        *,
        quarantine_root: Path,
        origin_bare_path: Path,
        bundle_path: Path,
        raw_bundle: bytes,
        base_sha: str,
        branch: str,
        ticket_paths: list[str],
        factory_allowed_paths: list[str],
        cfg: BundleCheckPolicy,
        reasons: list[str],
        since: tuple[str, ...] = (),
    ) -> BundleCheckResult:
        timeout = cfg.git_timeout_seconds
        temp_home = quarantine_root / "home"
        temp_home.mkdir(mode=0o700)
        bare_q = quarantine_root / "repo.git"

        # Clone into a BARE quarantine repo (zero working-tree checkout!)
        clone = _run_hardened_git(
            quarantine_root,
            temp_home,
            "clone",
            "--bare",
            str(origin_bare_path),
            str(bare_q),
            timeout=timeout,
        )
        if clone.returncode != 0:
            return BundleCheckResult(
                False,
                [f"Quarantine bare clone failed: {clone.stderr.decode(errors='replace')}"],
            )

        # Inspect bundle header prerequisites before fetching
        verify = _run_hardened_git(
            bare_q, temp_home, "bundle", "verify", str(bundle_path), timeout=timeout
        )
        if verify.returncode != 0:
            return BundleCheckResult(
                False,
                [f"git bundle verify failed: {verify.stderr.decode(errors='replace')}"],
            )
        header_prereqs = self._parse_bundle_header_prerequisites(raw_bundle)
        verify_prereqs = self._parse_prerequisites(verify.stdout.decode(errors="replace"))
        prereqs = header_prereqs or verify_prereqs
        if not prereqs or set(prereqs) != {base_sha}:
            reasons.append(
                f"Bundle prerequisites {prereqs} do not strictly match expected base_sha {base_sha}"
            )

        fetch = _run_hardened_git(
            bare_q,
            temp_home,
            "fetch",
            str(bundle_path),
            f"refs/heads/{branch}:refs/quarantine/head",
            timeout=timeout,
        )
        if fetch.returncode != 0:
            return BundleCheckResult(
                False,
                [f"Hardened bundle fetch failed: {fetch.stderr.decode(errors='replace')}"],
            )

        head_proc = _run_hardened_git(
            bare_q, temp_home, "rev-parse", "refs/quarantine/head", timeout=timeout
        )
        if head_proc.returncode != 0:
            return BundleCheckResult(False, ["Unable to resolve fetched bundle head"])
        head_sha = head_proc.stdout.decode().strip().lower()

        # Verify strict ancestry from base_sha
        anc = _run_hardened_git(
            bare_q, temp_home, "merge-base", "--is-ancestor", base_sha, head_sha, timeout=timeout
        )
        if anc.returncode != 0:
            reasons.append(f"Bundle head {head_sha} does not descend from base_sha {base_sha}")

        rev_list = _run_hardened_git(
            bare_q,
            temp_home,
            "rev-list",
            "--parents",
            f"{base_sha}..{head_sha}",
            timeout=timeout,
        )
        commits: list[str] = []
        for line in rev_list.stdout.decode().splitlines():
            parts = line.split()
            if not parts:
                continue
            commit_sha, parents = parts[0], parts[1:]
            commits.append(commit_sha)
            if len(parents) == 0:
                reasons.append(
                    f"Commit {commit_sha[:8]} is a root/orphan commit (forbidden in bundle)"
                )
            elif len(parents) > 1:
                reasons.append(
                    f"Commit {commit_sha[:8]} is a merge commit with {len(parents)} parents "
                    "(forbidden; linear history required)"
                )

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

        # Defense-in-depth: also validate the EXACT final base_sha..head_sha diff that
        # _extract_final_changes would push, so no merge/history quirk can bypass policy!
        self._inspect_final_diff(
            bare_q,
            temp_home,
            base_sha=base_sha,
            head_sha=head_sha,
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

        file_changes = self._extract_final_changes(
            bare_q, temp_home, base_sha, head_sha, timeout=timeout
        )
        # Only commits the checked history holds (base_sha, or one of base..head): a sha the
        # bundle does not reach is never diffed (it could be absent, or not an ancestor)
        known = {base_sha, *commits}
        changes_since = {
            s: file_changes if s == base_sha else self._extract_final_changes(
                bare_q, temp_home, s, head_sha, timeout=timeout
            )
            for s in dict.fromkeys(x.strip().lower() for x in since)
            if s in known
        }
        return BundleCheckResult(
            True,
            reasons=[],
            head_sha=head_sha,
            commits=commits,
            touched_paths=sorted(touched_set),
            file_changes=file_changes,
            changes_since=changes_since,
        )

    @staticmethod
    def _parse_bundle_header_prerequisites(raw_bundle: bytes) -> list[str]:
        """Parse `-<40-hex>` prerequisite lines directly from the git bundle header."""
        prereqs: list[str] = []
        # Git bundle header ends at the first blank line (`\n\n`).
        header_end = raw_bundle.find(b"\n\n")
        header_bytes = raw_bundle[:header_end] if header_end != -1 else raw_bundle[:8192]
        for line in header_bytes.decode("utf-8", errors="replace").splitlines():
            m = re.match(r"^-([0-9a-fA-F]{40})\b", line.strip())
            if m:
                prereqs.append(m.group(1).lower())
        return prereqs

    @staticmethod
    def _parse_prerequisites(verify_stdout: str) -> list[str]:
        prereqs: list[str] = []
        in_prereq = False
        for line in verify_stdout.splitlines():
            if re.search(r"requires th(?:is|ese)\b", line, re.IGNORECASE):
                in_prereq = True
                continue
            if in_prereq:
                m = re.match(r"^([0-9a-fA-F]{40})\b", line.strip())
                if m:
                    prereqs.append(m.group(1).lower())
        return prereqs

    def _inspect_diff_output(
        self,
        bare_q: Path,
        temp_home: Path,
        *,
        label: str,
        raw_stdout: bytes,
        ticket_paths: list[str],
        factory_allowed_paths: list[str],
        policy: BundleCheckPolicy,
        reasons: list[str],
        touched_set: set[str],
        scan_blobs_for_secrets: bool = False,
    ) -> None:
        tokens = raw_stdout.split(b"\x00")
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
                    reasons.append(f"{label} touches denied path: {rel}")
                if not (
                    _path_matches_any(rel, ticket_paths, ci=False)
                    and _path_matches_any(rel, factory_allowed_paths, ci=False)
                ):
                    reasons.append(f"{label} touches path outside allowed scope: {rel}")

            if new_mode == "120000" or old_mode == "120000":
                reasons.append(f"{label} introduces/modifies symlink: {paths_to_check}")
            if new_mode == "160000" or old_mode == "160000":
                reasons.append(f"{label} introduces/modifies submodule: {paths_to_check}")
            if not policy.allow_executable_flips and old_mode == "100644" and new_mode == "100755":
                reasons.append(f"{label} flips executable mode: {paths_to_check}")

            # Check blob size via cat-file -s BEFORE allocating blob into memory!
            if status != "D" and new_sha and new_sha != "0" * 40:
                size_proc = _run_hardened_git(
                    bare_q,
                    temp_home,
                    "cat-file",
                    "-s",
                    new_sha,
                    timeout=policy.git_timeout_seconds,
                )
                try:
                    blob_size = int(size_proc.stdout.decode().strip())
                except ValueError:
                    reasons.append(f"{label} unable to read blob size for {paths_to_check[-1]}")
                    continue
                if blob_size > policy.max_file_bytes:
                    reasons.append(
                        f"{label} file {paths_to_check[-1]} exceeds max_file_bytes "
                        f"({blob_size} > {policy.max_file_bytes})"
                    )
                    continue
                blob = _run_hardened_git(
                    bare_q,
                    temp_home,
                    "cat-file",
                    "-p",
                    new_sha,
                    timeout=policy.git_timeout_seconds,
                ).stdout
                if blob.startswith(LFS_POINTER_HEADER):
                    reasons.append(f"{label} adds Git LFS pointer: {paths_to_check[-1]}")
                if scan_blobs_for_secrets:
                    text = blob.decode("utf-8", errors="replace")
                    for secret_name, pattern in SECRET_PATTERNS:
                        if pattern.search(text):
                            reasons.append(
                                f"{label} file {paths_to_check[-1]} failed secret scan "
                                f"({secret_name})"
                            )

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
            bare_q,
            temp_home,
            "diff-tree",
            "--root",
            "--no-commit-id",
            "-r",
            "--raw",
            "-z",
            commit,
            timeout=policy.git_timeout_seconds,
        )
        self._inspect_diff_output(
            bare_q,
            temp_home,
            label=f"Commit {commit[:8]}",
            raw_stdout=raw_dt.stdout,
            ticket_paths=ticket_paths,
            factory_allowed_paths=factory_allowed_paths,
            policy=policy,
            reasons=reasons,
            touched_set=touched_set,
        )

        # Secret-scan the ENTIRE commit patch (catches secrets added & deleted in later commits!)
        patch = _run_hardened_git(
            bare_q,
            temp_home,
            "show",
            "--format=",
            commit,
            timeout=policy.git_timeout_seconds,
        ).stdout.decode("utf-8", errors="replace")
        for line in patch.splitlines():
            if not line.startswith("+") or line.startswith("+++"):
                continue
            for secret_name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    reasons.append(f"Commit {commit[:8]} failed secret scan ({secret_name})")

    def _inspect_final_diff(
        self,
        bare_q: Path,
        temp_home: Path,
        *,
        base_sha: str,
        head_sha: str,
        ticket_paths: list[str],
        factory_allowed_paths: list[str],
        policy: BundleCheckPolicy,
        reasons: list[str],
        touched_set: set[str],
    ) -> None:
        diff = _run_hardened_git(
            bare_q,
            temp_home,
            "diff-tree",
            "-r",
            "--raw",
            "-z",
            base_sha,
            head_sha,
            timeout=policy.git_timeout_seconds,
        )
        self._inspect_diff_output(
            bare_q,
            temp_home,
            label="Final diff",
            raw_stdout=diff.stdout,
            ticket_paths=ticket_paths,
            factory_allowed_paths=factory_allowed_paths,
            policy=policy,
            reasons=reasons,
            touched_set=touched_set,
            scan_blobs_for_secrets=True,
        )

    @staticmethod
    def _extract_final_changes(
        bare_q: Path,
        temp_home: Path,
        base_sha: str,
        head_sha: str,
        *,
        timeout: float = 30.0,
    ) -> list[FileChange]:
        diff = _run_hardened_git(
            bare_q,
            temp_home,
            "diff-tree",
            "-r",
            "--raw",
            "-z",
            base_sha,
            head_sha,
            timeout=timeout,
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
            _old_mode, new_mode, old_sha, new_sha, status = parts[:5]
            before = None if set(old_sha) == {"0"} else old_sha
            path = tokens[idx].decode("utf-8", errors="replace") if idx < len(tokens) else ""
            idx += 1
            if status.startswith(("R", "C")) and idx < len(tokens):
                dest = tokens[idx].decode("utf-8", errors="replace")
                idx += 1
                if status.startswith("R"):
                    changes.append(FileChange(path=path, content=None, old_sha=before))
                path = dest
                before = None  # the destination is new

            if status == "D":
                changes.append(FileChange(path=path, content=None, old_sha=before))
            else:
                blob = _run_hardened_git(
                    bare_q, temp_home, "cat-file", "-p", new_sha, timeout=timeout
                ).stdout
                changes.append(
                    FileChange(path=path, content=blob, mode=new_mode, old_sha=before)
                )
        return changes
