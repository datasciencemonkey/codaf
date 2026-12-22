# Open chats: online while idle, the same conversation on reconnect (#332, backend)

The fix the #311 spike proved (`open-chat-spike.md`, "Follow-up"), built into the wrapper and the
Sandbox target, with a live check on 9cefok (below).

## What runs now
- **No idle drop.** Each run's host gets `OMNIGENT_CONFIG_HOME=<work>/omni-config`
  (`codaf_wrapper.write_omni_config`, called by `start_omni_host`; `<work>` is the bundle dir's
  parent, so runs sharing a Sandbox each have their own). It holds a copy of the Sandbox's
  `~/.omnigent/config.yaml` with its top-level `runner:` block dropped (a duplicate key is
  ambiguous) and `runner: {idle_timeout_s: 0}` appended; 0600 in a 0700 dir, written through a
  tmp file with `O_EXCL | O_NOFOLLOW`, a link in place of the dir refused. The source is read
  only as a regular file or through the image's own link to `/run/lakebox/omnigent-config.yaml`
  (checked by realpath and again by inode after the open), so an agent's link to a credential
  file is never copied. The host's runners
  inherit the env var (Omnigent's runner env allowlist passes it), and Omnigent's runner reads
  the watchdog from `$OMNIGENT_CONFIG_HOME/config.yaml` at start (`runner/_entry.py`: missing
  key = 3600 s, `0` = off, a bad value fails the runner's start loudly).
- **Resume on reconnect** (`SessionResume`). The manifest's `omni.launch_args` (new) is what
  the app opened the session with (`omni.launch_args(plugin)`, a joined run's own skills plugin
  included; `sandbox._own_skills_plugin` feeds both). At the chat's start (just after the first
  reply's `result.json`) and on every idle read, the wrapper reads the run's Claude session id
  and, when it differs from the one it stored, sends
  `PATCH /v1/sessions/<id> {"terminal_launch_args": [*launch_args, "--resume", <id>]}` on the
  Sandbox's own token (the same identity that posts the task and `stop_session`; the field is
  owner-only, and the Sandbox token's `sub` is the owner). A failed PATCH is tried again 15 s
  later, offline reads included. Any later relaunch (the owner's message, Omnigent's own)
  starts claude with `--resume <id>`, in the same transcript file.
- **The id** (`claude_session_uuid`): the newest `<uuid>.jsonl` regular file (lstat) in the
  run's own project dir (`~/.claude/projects/<slug of its repo>`), the name `fullmatch`ed as a
  lowercase uuid (so a `\n` before `.jsonl`, upper case, `agent-*.jsonl` and
  `--flag.jsonl` never become an argument), and refused when any other project dir holds a
  `<that id>.jsonl` (a copy of another run's conversation is never resumed). The launch args
  come from the manifest, never from the session snapshot (which the agent could PATCH on the
  shared token); the wrapper rejects a list that already picks a conversation (`--resume`,
  `-r`, `--continue`, `-c`, `--session-id`, `--fork-session`) and stores nothing then.
- **A runner that goes away leaves the chat open** (`chat_loop`). With the watchdog off it no
  longer drops for idleness; what is left is a crash, a forced restart, or the owner's Stop in
  Omni. Omnigent's snapshot cannot tell those apart (after a Stop it reads `idle`,
  `runner_online: false`, `host_online: true`; the stop intent lives only in the server's
  memory, `_stop_host_runner_intentionally`), so nothing relaunches the runner on its own:
  Omnigent's Stop is "non-sticky" by design, and the owner's next message relaunches it (live,
  #311), with the stored `--resume`. The wrapper keeps storing the id while offline, and once no
  process carrying the host's `OMNIGENT_HOST_ID` other than the host is left
  (`omni_runner_alive`), it stops this run's claude (`stop_session_claude`): a killed runner's
  claude lives on in its old tmux pane (live), and two claudes must never write one
  conversation and repo. Before #332 two offline reads ended the chat (`omni_runner_lost`);
  only the first task's turn still fails that way. A reply cut off by the drop is not pushed on
  its own: its work goes out with the next finished reply.
- **The bubble.** `messaging.status_reason` lets an open chat whose runner alone is offline
  take a message (the message is what relaunches it); `WORKER_OFFLINE` stays for a host that
  is offline, and for a runner lost during the first task. Both clear on the next 15 s read
  once they are back (`test_the_worker_reads_omni_so_the_bubble_says_when_the_worker_is_offline`).
  - **Considered and dropped** (review round 1): the wrapper posting Omnigent's
    `{"type": "retry_session"}` after two offline reads. Live it brought both runners back in
    6-8 s with `--resume` and the code words recalled, but it would also undo the owner's Stop
    in Omni about 6 s later.
- **pf-guard.** `~/.partyfact/<run>/omni-config` is the agent's own config, never approvable,
  like `~/.omnigent/**`: Write/Edit/MultiEdit/NotebookEdit/patch targets by `normpath` and
  `realpath` (`_RUN_OMNI_CONFIG` in `_user_config_path`), a shell whose cwd is in it
  (`user_config_cwd`), and a shell command naming it as a path (`omni_config_mention`): the name
  or a glob on `omni-…` with a `/` beside it (`../omni-config/x`, `~/.partyfact/x/omni-c*/x`),
  or the bare name from a run's work dir (cwd `~/.partyfact/<run>`). Review round 1 found the
  first cut denying `ls backend/codaf/execution/omni*`, `grep 'omni[_-]'` and a commit message
  that said omni-config, never approvable; those pass now. The app's approval check
  (`approvals.assess`) has no cwd, so only the path forms count there. The judge's prompt lists
  it.

## Live check (9cefok, 2026-12-22)
`uv run --no-sync python scripts/spikes/reconnect_resume_cuj.py --profile 9cefok --out
.factory/reconnect-resume-332` (about 80 min; `--soak-minutes 0` runs R0, R2 and R3 only, about
6 min), as a background process, not the deployed app. It reuses the #315 CUJ's production chain
(`shared_sandbox_cuj.Cuj`): one `pf-spike-332-*` Sandbox (persistence off, deleted in
`finally`), `ug_upgrade` and `harden` once, then two real `SandboxTarget` omni runs of
`partyfact-live-test` in that one Sandbox (A takes it, B joins), each through the real launcher,
this tree's wrapper, its own host and the session `OmniSessions` opens (the owner's profile
token standing in for the secure-code sign-in). Each first task asks its worker to remember its
own code word (A `ORCHID-A7`, B `LOTUS-B9`).

RESULTS_TABLE

## Pitfalls found live
- **`~/.omnigent/config.yaml` is a link** to `/run/lakebox/omnigent-config.yaml` in the image
  (top-level key `host`). The first live run read it with `O_NOFOLLOW`, got `ELOOP`, and every
  omni run failed at once with `omni_host_exited` (no host log). The copy now follows that link
  only (`O_NONBLOCK`, so a FIFO never blocks the start).
- **A forced runner restart leaves the old tmux server and its claude running** (the tmux
  server is the host's child; neither carries `OMNIGENT_HOST_ID`), and a relaunch then put a
  second claude, with `--resume`, in the same repo (live, first run). Hence the sweep once the
  runner's processes are gone. A process count taken after a relaunch counts them otherwise.
- **The host is `/usr/bin/python3 /usr/local/bin/omnigent host --server …`**; its runners are
  `python3 -P -m omnigent.runner._zygote` processes in sessions of their own, with the host's
  `OMNIGENT_HOST_ID`. Killing those (not the host) is the forced restart.
- `pkill -f <script name>` from a shell whose own command line names the script kills that
  shell too (exit 144). Stop a background check by its pid.

## Not covered
- A per-run Sandbox's own inactivity timeout still ends an idle chat once nothing execs in it
  (#311 finding 6); the runner watchdog is a separate clock. A reusable `pf-box-*` has
  `inactivity_timeout` 0.
- A host process that exits still ends the chat (`omni_host_exited`), and while the host is
  offline the bubble says so and no message can bring the runner back.
- A runner that goes away waits for the owner's message: nothing brings it back on its own, so
  the bubble's latest reply and the chat's `worker_busy` stay as they were until then.
- Not seen by pf-guard, as for `~/.omnigent`: a script the agent writes and runs, a path built at
  run time, a glob without the `omni-` prefix (`../?mni-config/x`, `../*-config/x`), and a loop
  over the work dir (`for d in ~/.partyfact/<run>/*`); the judge reads them.
