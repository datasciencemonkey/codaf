# pf-guard "judge unavailable", pytest in workers, and the run's missing PR (#250)

The owner's first live dev run (`run_9549ab442a5e`, omni mode, 2026-12-21) reported that
pf-guard refused two shell commands with "judge unavailable", that pytest was not installed, and
that no PR appeared on `datasciencemonkey/partyfact-live-test`. All three were diagnosed live on
9cefok.

## 1. "judge unavailable": the judge's thinking ate its token budget
**Not the omni launcher.** The run's `hook_events.jsonl` shows the same pf-guard judge allowing 6
other shell calls in that run (`layer: judge`, 1.2–2.0 s each). Only one command was denied,
twice: the same text both times. So the judge could reach the AI Gateway: the failure was
specific to that command.

- **The message.** pf-guard records only the exception's type (`HookError`). Calling the
  installed `model_judge` in a hardened Sandbox gave `judge returned no JSON verdict`, in **6/10**
  calls headless and **8/10** under omni. On the Arca, with the same request, it was 23/30.
- **The cause.** `system.ai.claude-haiku-5-5` thinks by default (adaptive). The thinking block
  shares `max_tokens`. With `max_tokens: 200`, the reply was a `thinking` block plus a verdict
  cut off mid-reason (`stop_reason: max_tokens`), such as `{"decision": "allow", "reason":
  "Ordinary repository work: it appends…`. The `\{.*\}` regex then found no closing brace.
  Short, obvious commands finish inside 200 tokens. Longer ones (a heredoc plus `python -c`) do
  not. When #140 was verified, the model did not think, and it still sometimes does not, which
  is why most calls passed.
- **The fix** (`pf_guard.model_judge`):
  - the request sends `"thinking": {"type": "disabled"}` (the AI Gateway accepts it for
    `system.ai.claude-haiku-5-5`) and `max_tokens: 512`;
  - a reply with `stop_reason: max_tokens` is never parsed (its prefix can look like a
    verdict), and it still fails closed;
  - a `HookError`'s message goes to the approval record's `detail` (owner-only: the agent still
    sees just the type name). `HookError` messages never hold a token (`pf_common`); other
    exception types record nothing.
- **Measured** on the AI Gateway, 20 calls per variant, 4 in parallel:

  | Variant | Result | p50 / max latency | Max output tokens |
  |---|---|---|---|
  | default thinking, 200 | 13 cut off, 7 allow | 1.51 / 2.76 s | 200 |
  | default thinking, 1024 | 20 allow | 1.59 / 1.97 s | 279 |
  | **thinking disabled, 200** | **20 allow** | **1.17 / 1.93 s** | 116 |

- **Fail closed is unchanged.** Any judge exception still denies (`judge_unavailable`). pf-judge's
  `ai_decide` path was healthy throughout (it judged every output in the run).

## 2. pytest in workers
- **What the image has** (live, 2026-12-21): `/usr/bin/python` and `/usr/bin/python3` (3.12.3),
  **no pip** (`No module named pip`), **no pytest**, and `uv 0.13.10` at `/usr/local/bin/uv`
  (`root:root 0555`, on both the omni root-only PATH and the exec PATH). The system site
  `/usr/local/lib/python3.12/dist-packages` already holds packaging 26.3, pygments, the SDK and
  the Omnigent client.
- **`uv run --with pytest …` worked all along.** In the owner's run, the agent ran it right after
  writing a test for a function that did not exist yet. Collection failed on the ImportError, its
  `|| python -m unittest` fallback ran, and the agent concluded pytest was unavailable.
- **The fix.** The root bootstrap installs `files.WORKER_TOOLCHAIN` (pytest 9.2.0, pluggy 1.7.0,
  iniconfig 2.3.1, packaging 26.4, pygments 2.21.0) before the privilege drop. It uses this
  command:

  `uv pip install --no-config --no-cache --system --break-system-packages --python /usr/bin/python3 --only-binary :all: --no-deps --require-hashes -r /opt/partyfact/toolchain.txt`

  - There is no resolver and no sdist build, so no package code runs as root.
  - `--no-config` ignores any `uv.toml` or `pyproject.toml`; sudo has already reset the env.
  - It runs only if the uv is a root-owned regular file that its group and others cannot write.
  - The pin file is a fixed file in the install manifest, so the launcher and preparer verify it.
  - The install takes **0.37 s** live. Changing one hash makes uv print `Expected … Computed …`
    and install nothing. The files land `root:root` (`/usr/local/bin/pytest`, `…/dist-packages/
    {pytest,_pytest}`), so the agent can run them but not change them.
  - Side effect: packaging 26.3 is replaced by 26.4 in the image's system site. The live omni
    runs (Omnigent host on system Python) were unaffected.
  - **Best effort.** If the uv is untrusted, the download fails or it times out (60 s), the
    bootstrap logs `toolchain: skipped` in `bootstrap.log` and goes on without pytest.
- **Pitfall: an ERR trap with `set -E` inside an `if`.** A command substitution that fails
  inside a function called as an `if` condition **still trips the ERR trap**: the subshell
  inherits the trap but not the condition context. The first version
  (`case "$(stat …)" in`, `(cd / && uv …)`) wrote `bootstrap.failed` whenever the image had no
  uv. Use `x="$(cmd || true)"`, and keep the failing command in the function itself, not in a
  subshell.
- pf-judge's `EXEMPT_PROGRAMS` already skips pytest output (spec §9.2). Nothing in the guard
  changed for the toolchain.

## 3. The run's PR
`GET /api/runs/run_9549ab442a5e` (the owner's U2M token through the Apps proxy) answered:
- state `needs_human`, stage `publishing`;
- `summary: "GitHub is not connected, so the pull request was not opened. Connect GitHub in
  Settings, then retry the run."`

`/api/connections` showed `github: disconnected` and `ready_for_runs: false`. The app was
redeployed at 06:31:55Z, eleven minutes before the run, and the GitHub token lives only in
process memory (AGENTS.md §2 rule 1). No branch `codaf/900000001-run_9549ab442a5e` exists on the
repo. Publishing behaved as designed. The open question is that the run was dispatched while
`ready_for_runs` was false.

## Reading a live app (how-to)
- **`databricks apps logs <app>`** needs an OAuth (U2M) token. With `DATABRICKS_TOKEN` it fails
  with `OAuth Token not supported for current auth type pat`. What it calls is the websocket
  `wss://<app-url>/logz/stream`. Python `websockets` with the SDK profile's `Authorization`
  header and `Origin: <app-url>` streams the same JSON lines (`source`, `timestamp`, `message`).
  The buffer held only the last ~275 lines (about 2 minutes on a busy app), so read it soon after
  the event.
- GET routes (`/api/runs/<id>`, `/api/floor/runs/<id>`, `/api/connections`) answer the owner's
  U2M bearer through the Apps proxy (owner + JWKS; no Origin/CSRF on GET).
- The owner's run folder (`/Workspace/Users/<owner>/.partyfact/runs/<id>/`) keeps
  `hook_events.jsonl`, `approval_requests.jsonl` and `events.jsonl` after the Sandbox is gone.
  `w.workspace.download` reads them.

## Live verification (9cefok, 2026-12-21, `pf-spike-250-*` Sandboxes, persistence off, all deleted)
`/tmp` script: the real `SandboxTarget` (a pf-spike name patched in), `SandboxWorkerPreparer`,
wrapper, `WorkspaceRunFolderReader` and `OmniSessionVerifier`, on the public live-test repo.
After `result.json` it runs diagnostics in the same Sandbox: the toolchain, the installed
`model_judge` called directly 10 times on the failing command, and the fail-closed probes.

| Run | Code | Result |
|---|---|---|
| headless, farewell (the owner's ticket and the failing command, verbatim) | `main` | 3 × `judge_unavailable` on that command (all its retries); the agent gave up and committed nothing; direct judge 6/10 `judge returned no JSON verdict`; `python -m pytest`: `No module named pytest` |
| omni, farewell | `main` | 1 × `judge_unavailable`, the retry passed; direct judge 8/10 failed; no pytest |
| headless, farewell | fixed | 5 × pf-guard `judge` allow, **0 denials**; direct judge **10/10**; `python -m pytest -q` and `pytest -q`: `2 passed`; 1 commit, `ok`, 64 s |
| omni, farewell | fixed | 5 × `judge` allow, **0 denials**; direct judge **10/10** (max 1.92 s); both pytest forms `2 passed`; 1 commit, `ok`, 92 s; session verified |
| omni, deny (base64-hidden `databricks secrets list-scopes` via `python3 -c`, which no regex layer matches) | fixed | `git commit` allowed; the hidden call **denied by the judge** (`layer: judge`, the reason kept in the record only); run `ok` |
| fail-closed probes (same Sandbox, hooks with `--config` copies) | fixed | pf-judge, repo `Read`, warehouse id `0000000000000000`: **block** `judge_unavailable_fail_closed` (220 ms); pf-guard `ls` with a missing judge model: **deny** `judge_unavailable`, detail `HTTP 404 from …/ai-gateway/anthropic/v1/messages`; both pass with the real config |

No `pf-spike-250-*` Sandbox or `spike250-*` run folder is left (listed after the last run).
