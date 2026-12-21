# Git Bundle Validation & Execution Know-How

Verified lessons captured while building CoDAF Issue #5 (`BundleChecker`, `GateEvaluator`, `FactoryWorker`).

## Never Use `str.lstrip("./")` on Path Patterns (Dotfile Security Bug)
- Python's `str.lstrip("./")` strips **any character in the set `{'.', '/'}`**, silently turning `".github/**"` into `"github/**"` and `".gitmodules"` into `"gitmodules"`, completely disabling dotfile deny-lists!
- Always strip leading relative prefixes with `while p.startswith("./"): p = p[2:]` followed by `p.lstrip("/")`, and test case-insensitive `.GitHub/workflows/...` against real git bundles.

## Hardened Bare-Repo Bundle Quarantine (`backend/codaf/publisher/bundle_checker.py`)
- Clone into a **bare** temp repo (`git clone --bare`) — zero working-tree checkout — with `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `HOME=<temp_dir>`, `-c transfer.fsckObjects=true`, `-c fetch.fsckObjects=true`, and `-c core.hooksPath=/dev/null`.
- **Evil-Merge Bypass Trap (`#34`):** Plain `git diff-tree -r --raw -z <commit>` outputs **nothing** for merge commits (2+ parents) and skips root commits without `--root`! An attacker can hide `.github/workflows/evil.yml` in a merge commit's resolution and sail past per-commit inspection into `_extract_final_changes`. Always:
  1. Run `git rev-list --parents <base>..<head>` and explicitly reject merge (`len(parents) > 1`) and root (`len(parents) == 0`) commits.
  2. Run the full policy & blob secret-scan check directly over the **final `base_sha..head_sha` diff** as defense-in-depth.
- **Single-Prerequisite Bundle Header Trap:** `git bundle verify` prints `"The bundle requires this ref:"` (singular) for 1 prerequisite and `"requires these N refs:"` (plural) for >1. Parse `-<40-hex>` lines directly from the raw bundle header (before `\n\n`) and assert `set(prereqs) == {base_sha}` (non-empty).
- **Blob OOM Guard:** Always call `git cat-file -s <sha>` and reject if `size > max_file_bytes` *before* calling `git cat-file -p <sha>`.
- Scan **every commit** in `rev-list base_sha..head_sha` (not just the tip) so secrets committed and deleted in a later commit are still caught before push.
- Offload `check_bundle` via `asyncio.to_thread` (`check_bundle_async`) and enforce explicit `subprocess.run(..., timeout=...)`.

## Foreground Wrapper & PTY Hardening (`#59`, `#63`)
- **Never use `asyncio.StreamReader.readline()` on agent `stream-json` output:** Python's default 64 KiB `StreamReader` limit raises `ValueError: Separator is not found, and chunk exceed the limit` on large tool-result lines. Pump raw chunks via `await proc.stdout.read(65536)` instead.
- Launch harnesses with `start_new_session=True` and terminate the whole process group via `os.killpg(proc.pid, signal.SIGKILL)` on timeout so grandchildren holding stdout open cannot hang cleanup.
- After `pty.fork()`, wrap child `os.execve(...)` in `try/except BaseException: os._exit(127)` so a bad shell binary never continues running the FastAPI parent process. Reap exited PTY children (`os.waitpid(pid, os.WNOHANG)`) to free `CapacityGuard` slots, use `codecs.getincrementaldecoder("utf-8")` across reads, and enforce single active WS attachment (`4409`).

## Worker Stall Suspension During `PAUSED_AUTH`
- `FactoryWorker.detect_stalls()` MUST be suspended while `broker.auth_state() == "PAUSED_AUTH"` so in-flight Sandboxes waiting for the owner to renew their 24h device-code sign-in are not falsely transitioned to `needs_human`.

## Full Fenced Worker Pipeline & Standalone `codaf_wrapper.py` (`#55`, `#65`)
- `FactoryWorker.tick()` executes 6 deterministic leader-fenced phases: `write_heartbeat` → `claim_intake_items` (`fenced_tx`) → `reconcile_active_runs` (`running → publishing → in_review | needs_human` via `BundleChecker` + `GitHubPublisher`) → `resume_answered_runs` → `dispatch_queued_runs` (`GateEvaluator` 6 checks → `RunBundleCompiler` → `ExecutionTarget` in tracked task) → `detect_stalls` / `prune_old_run_folders`.
- Immediate wake (`worker.wake_event`) is triggered on ticket approval, intake enqueue, Path A run launch, run input reply, and background target task completion so the worker loop reacts immediately instead of waiting for the 60s timer.
- `backend/codaf/execution/codaf_wrapper.py` is stdlib-only and uploaded directly by `SandboxTarget.start()` alongside `manifest.json` and `instructions.md` (the compiled `mcp.json` was removed in #259).

## Persistent Multi-Turn Anthropic Orchestrator & Real MCP JSON-RPC (`#64`, `#66`, `#67`, `#68`)
- `codaf.turns` stores verbatim assistant `thinking` + `signature` + `text` content blocks so multi-turn Opus 5.5 conversations replay byte-identical prefixes across turns and restarts (preserving prompt cache + thinking binding).
- Escape raw HTML tags (`escape_markdown_html`) instead of stripping `<` / `>` characters, which silently corrupted SQL comparisons (`revenue > 1000 AND cost < 500`).
- `GenieOneClient` speaks standard streamable-HTTP MCP JSON-RPC 2.0 (`initialize`, `tools/list`, `tools/call`) tracking `Mcp-Session-Id` per service and chaining `genie_ask → genie_poll_response → genie_get_query_result` via `ask_and_poll()`.
- Never fall back silently to `MockLLMClient` in `/api/tickets/draft`; prefer `AnthropicOrchestrator.draft_structured_tickets()` using `output_config.format` JSON schema (zero `temperature`) grounded on `factory.config.allowed_paths` and open `codaf.tickets`, returning `503` when unconfigured.
