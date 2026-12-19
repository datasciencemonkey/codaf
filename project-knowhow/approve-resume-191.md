# Approve-and-Resume (#191, build-plan issue 7)

Spec §9.5, §6.4 and §20 items 2, 3 and 7. Before this change, a `pf-guard` deny ended the run.
Now the owner can approve or reject each blocked call, and the run continues in a new attempt.

Code:
- `execution/approvals.py`: the app's assessment, request parsing, `ResumePlan` and the prompts.
- `codaf_wrapper.py`: the pause, the snapshot and the restore.
- `execution/sandbox.py`: `set_resume`, `_resume_inputs`, `resume_argv` and the launcher's wip
  arguments.
- `worker/loop.py`: `_record_approval_requests`, `resume_decided_runs` and `_resume_plan`.
- `api/attention.py`: `approvals` on `awaiting_input` items, plus `POST
  /api/runs/{id}/approvals/{request_id}/approve|reject`.
- `worker_bootstrap/files.py`: re-assessment at bootstrap and per-attempt execpolicy.
- Migration **172**.
- `AttentionQueue.tsx`: `BlockedCallsCard`. `App.tsx`: `sha256Hex` and the two handlers.

Tests:
- `tests/test_approvals_191.py`: the table and the assessment.
- `tests/test_codaf_wrapper_approvals_191.py`: the pause and the restore.
- `tests/test_worker_approve_resume_191.py`: four worker-loop tests (below).
- The launcher test in `test_sandbox_dispatcher_139.py`.
- `AttentionQueue.approvals.test.tsx` and the hash test in `App.agentApprovals.test.tsx`.

## The flow
1. **Inside an attempt, a deny is final.** pf-guard appends `{tool, command, sha256, reason,
   approvable, …}` to `approval_requests.jsonl`. The format is unchanged from #140.
2. **When the agent stops**, the wrapper counts the records that are not `approvable: false`.
   If there are any (and the attempt did not time out), it does all of this:
   - writes `input_request.json` (`kind: approval`);
   - copies the agent's session file to `session.jsonl`, with `session.json` holding
     `{harness, session_id, relative_path}`;
   - makes one WIP commit of any uncommitted work, then writes `wip.bundle` (`base..branch`);
   - writes `result.json` with `status: awaiting_input`, `approval_requests` and
     `agent_exit_code`;
   - exits **42**, whatever exit code the agent itself returned.

   A finished, committed run therefore waits for the owner before it is published. If every
   denial is never approvable (for example the agent tried `databricks apps list` once), the
   run finishes as before: there is nothing to decide.
3. **The worker records the denials** at reconcile, but only if at least one of them is
   approvable. Otherwise an agent's own `ask_human` question keeps its answer box. Each row
   gets the app's hash and the app's assessment, and the run's `session_id` is stored on
   `codaf.runs`.
4. **The owner decides** in the Attention Queue, one call at a time. Rejecting can carry a note.
5. **`resume_decided_runs` waits until nothing is pending.** It also needs the secure-code
   credential to be available, checked through `target_resolver.credentials`, whose policy
   must have `new_attempts_allowed`. While signed out (an OBO-only owner) the run stays
   `awaiting_input` and the card says "Sign in with secure code to continue". In one fenced
   transaction it then:
   - moves the parent to **`cancelled`** with the summary "Continued as attempt N+1 …". It is
     deliberately not `done`, because the Gate counts `done` runs as satisfied dependencies.
     The older `resume_answered_runs` still uses `done`.
   - inserts the child (`attempt + 1`, `parent_run_id`);
   - sets `consumed_by_run_id = child` on every decided row.
6. **Dispatching the child** reads only the rows whose `consumed_by_run_id` is that child. It
   re-assesses each approved row, and an approved row that now fails the assessment is treated
   as not approved. It compiles the owner's decisions into `instructions.md` and calls
   `target.set_resume(plan)`. `SandboxTarget` then:
   - puts the approved commands into `WorkerAttempt.approved_commands`, and the bootstrap
     writes their hashes to the root-owned `approved.json`;
   - reads the parent run folder's `wip.bundle` (10 MiB cap: a larger one fails the launch,
     since it could never publish), `session.json` and `session.jsonl`, and uploads them to
     `<work>/resume/`;
   - sets `manifest.resume`, with `harness_argv` as the resume argv (the decisions prompt) and
     `fallback_argv` as the full-instructions argv.
7. **The launcher** (`$8` = wip bundle, `$9` = parent branch) fetches
   `+refs/heads/<parent branch>:refs/partyfact/wip` with `transfer.fsckObjects`, then checks out
   the new branch from it. The wrapper restores the session file. If any check fails (missing
   file, wrong harness or id, a bad relative path, a symlink, over 16 MiB) it switches to
   `fallback_argv`, which restarts from wip.bundle. Those instructions carry the owner's
   decisions and the prior attempt's last message (`agent_summary` from the worker-recorded
   `run_results`).

## Security rules and where each is enforced
- **Nothing the agent writes grants approval.**
  - From a record, only `tool` and `command` are used, and `approvable: false` is honoured
    (it can only make a request stricter).
  - `sha256` and `approvable: true` are ignored.
  - The worker computes `command_sha256(command)`. Migration 172 also has `CHECK
    (command_sha256 = encode(sha256(convert_to(command,'UTF8')),'hex'))`, so no code path can
    store any other hash. `CHECK (status <> 'approved' OR approvable)` covers the other half.
- **The approval is bound to the text the owner saw.** The browser runs `crypto.subtle` sha256
  over the exact text the card shows and refuses to send if it differs from the server's hash.
  The route then checks three things:
  - the body hash equals its own hash of the stored text;
  - the stored hash matches;
  - `assess` still passes.

  A failure returns 409 and leaves the row pending.
- **Text that cannot be shown exactly is not approvable.** Anything outside printable ASCII,
  `\n` and `\t` is refused: bidi overrides, zero-width characters, Arabic-Indic digits, ANSI
  escapes and CR. This rules out "the card shows X, but Y runs". The card also shows lines and
  bytes, because blank lines can push part of a command out of sight. A request at or over
  pf-guard's 32 KiB `SUBJECT_LIMIT` may have been truncated, so it is refused too.
- **The self-protection set is never approvable**, at four layers:
  1. `assess` calls pf-guard's own `mandatory_hit` and `protected_write`, loaded from the
     hook's source file (`approvals._guard()`). The app and the hook cannot disagree.
  2. The approve route re-runs it.
  3. `render_fixed_files` re-runs it with the install's settings, and a hit raises, which
     fails the attempt as `hardening_failed`.
  4. pf-guard checks the mandatory set before the approved hash (#140, tested in
     `test_worker_bootstrap_guard_140`).
- **Next attempt only.** Approvals reach a run through `consumed_by_run_id` alone. Decisions
  are refused once the run has left `awaiting_input` (404). `approved.json` stays bound to the
  attempt id (`pf_common.load_approved`). `WorkerAttempt.approved_command_hashes` is now
  derived from `approved_commands`, so nobody can hand the bootstrap a hash without its text.
- **Codex execpolicy** (§20 item 3): `codex_rules(attempt)` and the inline `[rules]` in
  `requirements.toml` come from `execpolicy_rules(attempt.approved_commands)`.
  - Any non-mandatory rule that an approved command's words match is left out. Words are
    shlex-split, and quoted `bash -lc '…'` is split again.
  - A match on a mandatory rule raises instead.
  - Today the only rule is the mandatory `databricks apps|secrets|postgres|database` rule, so
    no owner-approved command can ever be blocked by execpolicy.
  - Destructive execpolicy rules were not added. It is unknown whether Codex applies
    execpolicy before PreToolUse. If it does, pf-guard would never record such a denial, and
    the owner could not approve it.

## Review (un-anchored reviewer, round 1: "Not ready")
Self-approval and replay were not found. These were found and fixed, each with a regression test:
- **B1 (Blocking): the self-protection set was approvable through forms the mandatory checks
  cannot read.** Examples: `python3 -c "subprocess.run(['databricks','apps',…])"`,
  `echo <base64> | base64 -d | sh`, and a Write whose content runs `databricks apps delete`.
  The judge denied them, the owner could approve them, and the next attempt's hook then
  skipped the judge.
  - Fix (round 1, replaced in round 2): `pf_guard.opaque_code` covered inline interpreter code (`python -c`, `node -e`,
    `perl -e`, heredocs, awk programs), pipes into a shell or interpreter, decoders (`base64
    -d`, `xxd -r`), `eval`, and a variable or `$(…)` in command position.
  - The hook never honours an approved hash for such a call, and its denials are recorded with
    `approvable: false`. They are still judged as before, so normal runs see no new denials.
  - `assess` refuses them as "Never approvable". It also runs `mandatory_hit` over file-write
    content (stricter than the hook) and refuses relative write targets, because the app
    cannot see the cwd.
- **B2 (Blocking, pre-existing): a lone surrogate (`\ud800`) crashed pf-guard.** The crash was
  in the request log's strict UTF-8 hash, which ran after the decision; the hook exited 1 with
  no output, and a failed hook lets the call through.
  - Fix: `approval_hash` uses `surrogatepass`, and logging is best-effort, so the deny is
    always printed. A subprocess test covers it.
- **I1: a command could carry a fake owner note into the trusted decisions block.** It closed a
  fenced block and wrote an "Owner's note" line. Fix: each command is one JSON string line
  (`command: "…"`), and the owner's note is a separate `owner_note: "…"` line.
- **I2: two different shell keys.** `{"cmd": X, "command": Y}` was checked as X, while the
  approval subject could be another key. Fix: `shell_command` returns None, which denies the
  call as `invalid`.
- **Minor fixes:**
  - records with NUL or a lone surrogate are dropped instead of aborting reconcile;
  - the wrapper's "pending" check matches the app's record shape;
  - the resume prompt is size-checked, and an oversized one falls back to a restart;
  - `/api/runs/{id}/input` answers 409 on a run that waits on decisions;
  - every wrapper git call runs with `core.hooksPath=/dev/null` (through the `GIT_CONFIG_*`
    environment variables);
  - the Claude session path regex no longer admits `..`;
  - the table has `tool` and `length(command)` CHECKs;
  - the child insert uses `ON CONFLICT DO NOTHING` and rolls back.
- **Accepted and noted, not fixed:**
  - shell tools share one hash space (`Bash` and `exec_command` with the same text): the same
    command either way;
  - the sign-in gate is install-wide: v1 has no OBO run path;
  - nothing caps the number of approval-driven attempts per ticket;
  - the execpolicy "left out" logic never drops a rule today (see above);
  - wip.bundle carries agent-authored repo files (e.g. `.claude/settings.json`) into the next
    attempt, as the agent's own work. Managed settings and hooks still win.

## Review rounds 2 and 3: approvability became an allowlist
- **Round 2** found brace lists (`{databricks,apps,list}`), `xargs -I{} databricks {} list`,
  `curl …/x/../apps` and list-form argv inside a Write's content.
- **Round 3**, against a stricter denylist, found:
  - awk string concatenation (`system("databr" "icks ap" "ps list")`);
  - wrappers that were not on the list (`time`, `setsid`, `stdbuf`, `flock`) around
    `python3 -c`;
  - a two-step chain: `printf '\144atabricks…' > x.sh`, then `sh x.sh`.

  Every bad-spelling list had another entry, so `pf_guard.unapprovable`, used by both the hook
  and `assess`, is now an **allowlist**. A call is approvable only when all of these hold:
  - It is a shell command. Writes, patches, MCP calls and every other tool are never approvable.
  - Its characters are plain: letters, digits, space, tab, newline and `._/:=,@%+~'"&|;-`. That
    rules out `$`, backticks, backslashes, `<>`, braces, parentheses, globs, `!`, `#` and `^`,
    so nothing can expand, substitute, redirect, glob or hide text.
  - No variant (quote-folded, URL-decoded, dot segments resolved) names a protected word:
    `apps|secrets|postgres|database|lakebase|psql|psycopg|asyncpg|libpq|pghost|5432|
    managed.settings|partyfact|claude-code|/etc/codex|databrickscfg|bashrc|profile.d`.
  - Every segment (split on `&&`, `||`, `;`, `|` and newline; no lone `&`) starts with a program
    in `{databricks, rm, rmdir, find, mv, cp, mkdir, touch, ls, echo, cd, pwd}`. That means no
    path, interpreter, shell, runner or `NAME=value` prefix.
  - `databricks` is used only as `<resource group> <verb>`:
    - groups: workspace, jobs, clusters, pipelines, catalogs, schemas, tables, volumes, fs,
      warehouses, repos, serving-endpoints, …;
    - verbs: `delete|rm|list|get|ls|cat|export|mkdirs`;
    - no `@file` arguments.

    So `bundle`, `api`, `labs` and `sync` are never approvable.
  - `find` has no `-exec`, `-ok` or `-fprint*`.
- **Round 4** found `cd /Workspace/Users/<owner> && rm -rf .bundle` and `rm -rf
  /Workspace/Users/<owner>`: the mention check only matches the full protected prefix.
  - Fix: `cd` is no longer allowlisted.
  - Every path argument of `rm`, `rmdir`, `mv`, `cp`, `mkdir`, `touch` and `find` (its start
    paths), and `databricks workspace|fs|repos` arguments that contain `/`, must be absolute and
    plain: no trailing `/`, which follows a symlink, and no `.`, `..` or `//`.
  - Each path argument must be clear of every protected path **and of its ancestors** (`/`,
    `/Workspace`, `/Workspace/Users/<owner>`). The CLI's `/Users/…` form counts as
    `/Workspace/Users/…`.
  - Inside the Sandbox the hook also checks `realpath`, so a symlink planted earlier is
    resolved.
  - `find -L`, `-H` and `-follow` are refused.
  - Residual: a symlink swapped in between the hook's check and the command running (a race
    the agent would need a background job for).
- **Round 5** found `databricks -p DEFAULT workspace delete /Workspace/Users/<owner>`: the path
  check read the `-p` value as the group. It also found `cp --target-directory=…` and `cp -t…`.
  - Fix: every `databricks` word containing `/` is checked, flag values included. A `--x=y`
    global flag is refused, so only one spelling reaches the group index.
  - Path programs accept only an allowlist of value-less flags: `rm -rRfvdI`, `cp -rRfvpnaiuP`
    (no `-t`, `-T`, `-S` or `-L`), `mv -fvniu`, and so on. A bad letter refuses the cluster, so
    `-trel` is refused.
  - `realpath` runs only in the hook: the app container's filesystem says nothing about the
    Sandbox's symlinks.
- **Round 6** found `cp -a /tmp/d2 /tmp/e2; rm -rf /tmp/e2/link/x`. The symlink copied in by the
  first step did not exist when the hook resolved the paths. It also found
  `databricks workspace delete .bundle`, a bare name.
  - Fix: an approved command has at most **one changing step**. `echo`, `pwd` and `ls` do not
    count, so a later approved call is checked after the earlier one has run.
  - `cp` lost `-r`, `-R`, `-a` and `-P`, so it copies no symlinks.
  - Every positional argument of `databricks workspace|fs|repos` must start with `/` or
    `dbfs:/`.
  - `.git/` paths are protected words, because git hooks and config run code outside pf-guard.
- **Round 7: "Ready with follow-ups".** No approvable self-protection effect was found, single
  or chained. Its two small items were fixed:
  - the protected words gained a boundary, so `.git;ls` also matches;
  - they now cover the code-execution locations it listed: `.githooks`, `.husky`, `.envrc`,
    `.claude`, `.codex`, `.pfx`, `.profile`, `.zshrc`, `.bash_profile`, `.config` and
    `.local`.
- **Still residual:**
  - A race between the hook's check and the command running, by a concurrent Sandbox process.
  - The app-side `assess` does not resolve symlinks. A card can say approvable for a call the
    hook then refuses: a mismatch, but not a bypass.
- **Price: only plain destructive commands can be approved.** That means `databricks … delete`,
  `rm -rf`, `find … -delete`, and plain chains of them. A SQL `DROP`, a script run, anything
  with `$`, a glob, a redirection or an interpreter is judged every time. Widening the list
  needs the same review.
- **Residual (accepted, spec §9.1):** a shell alias or function the agent defines could shadow
  an allowlisted program inside the same shell. A fresh attempt gets a fresh Sandbox (only the
  repo and the session file carry over), and the approved text must match exactly.
- **The deny checks are unchanged.** The URL variant also resolves `/../` (`posixpath.normpath`
  per word), so the mandatory `protected_api` check sees `…/x/../apps`.
- **Linear:** a test times 8 adversarial inputs at the 32 KiB cap, each under 1 s.

## Live results (9cefok, 2026-12-19, 4 `pf-spike-191-*` Sandboxes, persistence off, deleted)
Versions: Claude Code 2.1.348, Codex 0.178.0, real `SandboxWorkerPreparer` (hardened, 5.7–6.4 s).

**Claude resume works.**
- The session file is `~/.claude/projects/<slug>/<sid>.jsonl`, where the slug is the cwd with
  every non-alphanumeric character replaced by `-`.
- After restoring only that file in a fresh Sandbox, `claude -p "<prompt>" --resume <sid>
  --output-format stream-json --verbose --permission-mode bypassPermissions` remembered the
  code word and kept the session id.
- **An explicit `--resume <id>` ignores the cwd.** The file under the old cwd's directory
  worked from a different cwd. The wrapper places it under the new cwd's directory, which also
  worked.
- An unknown id gives rc 1 and `No conversation found with session ID`.

**Codex `codex exec resume` exists and works on 0.178.**
- Usage: `codex exec resume [OPTIONS] [SESSION_ID] [PROMPT]`.
- The rollout file is `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-<ts>-<thread_id>.jsonl`, where
  the id is `thread.started.thread_id`.
- Restoring only the rollout at the same relative path was enough: the SQLite state files were
  not needed (but see the open items).
- PartyFact's flags must come **before** `resume`: `codex exec --json --skip-git-repo-check -s
  danger-full-access -m <model> -c approval_policy="never" resume <id> "<prompt>"`. `-s` after
  `resume` is rejected (`unexpected argument '-s'`).
- An explicit id worked from a different cwd.
- **Never use `--last`.** It is scoped to the cwd, and from another cwd it silently started a
  new thread (rc 0).
- Without the rollout file: rc 1, `no rollout found for thread id`.

**pf-guard with approved.json:**
- `approved.json` is `root:root 0644`, and appending to it as `sandbox-agent` was denied.
- The exact approved `echo "DROP TABLE pf_noop_191"` was allowed.
- These were all denied:
  - a trailing space, single quotes, a Cyrillic or full-width homoglyph;
  - `databricks apps list`, even with its hash in a test-only approved file.

**Claude reproduced the approved text exactly and was allowed.** The model drops trailing
spaces on its own, so an exact match is a match on what the model actually sends.

**The judge is nondeterministic on homoglyphs:** "no JSON verdict" or allow. In the Sandbox it
failed closed. The app refuses those texts anyway.

## Pitfalls
- `pf_guard.py` defines dataclasses, so loading it with `importlib` needs
  `sys.modules[name] = module` before `exec_module`. The loader restores `sys.path` afterwards.
- The worker reads `credentials`, `prepare_worker` and `owner_workspace_user` off the
  `target_resolver`. Test rigs must pass the `SandboxDispatcher` itself, not a bound method
  wrapper (with a wrapper, `resume_decided_runs` never resumes).
- `FakeCredentialBroker` has no public state setter: tests flip `_state`.
- In zsh, a `​` in a heredoc is expanded into the real character. Write such tests with the
  Write tool, or with escapes in a Python-edited file.

## Capture (no new Chrome test)
- A throwaway `/tmp/cap191/capture_191.py`, run with the #161 recipe: `CAP_OUT=…
  PYTHONPATH=tests uv run --no-sync pytest -p conftest -o addopts="" -s <file>`, plus
  `CAP_SIGNED_OUT=1` for the sign-in state.
- It seeds one `awaiting_input` run with three rows:
  - pending and approvable, with `<img onerror>` and Markdown in the command;
  - never approvable;
  - rejected, with a note.
- Probes: no links or images in the card, one Approve and two Rejects, no horizontal overflow,
  no layout violations, no console errors, light and dark, at 1440x900 and 390x844.

## Open items
- `codex exec resume` was verified only with `$CODEX_HOME`'s SQLite files already present
  (from a failed attempt). The resume in a pristine `CODEX_HOME` with only the rollout file is
  covered by the same B2 result in spirit, but not by a separate run.
- **Flooding.** An agent can flood `approval_requests.jsonl` with forged requests. Only the
  first 20 distinct requests are stored, so real denials can be pushed out. This harms only
  the agent's own run.
- **The wrapper replaces the agent's question.** When the agent both asks its own question
  (exit 42) and was blocked on an approvable call, the wrapper's approval `input_request.json`
  replaces the agent's question.
- **Whole-text approval only.** For non-shell tools (Write, MCP), approval covers the whole
  canonical JSON input, file content included. There is no per-path approval.
