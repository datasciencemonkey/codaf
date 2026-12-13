# Git Bundle Validation & Execution Know-How

Verified lessons captured while building CoDAF Issue #5 (`BundleChecker`, `GateEvaluator`, `FactoryWorker`).

## Never Use `str.lstrip("./")` on Path Patterns (Dotfile Security Bug)
- Python's `str.lstrip("./")` strips **any character in the set `{'.', '/'}`**, silently turning `".github/**"` into `"github/**"` and `".gitmodules"` into `"gitmodules"`, completely disabling dotfile deny-lists!
- Always strip leading relative prefixes with `while p.startswith("./"): p = p[2:]` followed by `p.lstrip("/")`, and test case-insensitive `.GitHub/workflows/...` against real git bundles.

## Hardened Bare-Repo Bundle Quarantine (`backend/codaf/publisher/bundle_checker.py`)
- Clone into a **bare** temp repo (`git clone --bare`) — zero working-tree checkout — with `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `HOME=<temp_dir>`, `-c transfer.fsckObjects=true`, `-c fetch.fsckObjects=true`, and `-c core.hooksPath=/dev/null`.
- Scan **every commit** in `rev-list base_sha..head_sha` (not just the tip) so secrets committed and deleted in a later commit are still caught before push.
- Check `git diff-tree -r --raw -z` for symlinks (`120000`), submodules (`160000`), unexpected executable flips (`100644 -> 100755`), Git LFS pointer headers (`version https://git-lfs.github.com/spec/v1`), and `ticket.paths ∩ factory.allowed_paths`.

## Worker Stall Suspension During `PAUSED_AUTH`
- `FactoryWorker.detect_stalls()` MUST be suspended while `broker.auth_state() == "PAUSED_AUTH"` so in-flight Sandboxes waiting for the owner to renew their 24h device-code sign-in are not falsely transitioned to `needs_human`.
