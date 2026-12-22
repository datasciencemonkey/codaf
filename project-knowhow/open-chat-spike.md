# Open worker chats and two workers in one Sandbox: the spike (#311)

The live check before building the open-chat design
(`docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md`, PR #310). It ran on 9cefok on
2026-12-22. The script is `scripts/spikes/open_chat_spike.py`, and its pure helpers are tested in
`tests/test_open_chat_spike_311.py`. Reports land in `.factory/open-chat-spike-311*/report.json`,
which is git-ignored and redacted.

## Three things fail as the design stands (the third has a verified fix, below)
1. **A second worker cannot start in a Sandbox as the code is today.** The second `omnigent host`
   exits with "A host daemon is already running for this server". It works once each run's host
   has its own `OMNIGENT_DATA_DIR` **and** its own `OMNIGENT_HOST_NAME` (verified).
2. **"Delivered" and the worker's latest reply cannot be read from Omnigent** while
   `allowManagedHooksOnly: true` stays (the owner's secure choice, #217):
   - `/items` has no messages;
   - `pending_inputs` never clears.

   Both can be read from the run's Claude transcript in the Sandbox (verified).
3. **An open chat loses its conversation when its Omnigent runner restarts.**
   - **Verified, with a forced restart** (runs 6 and 7). After the runner is ended, the next message
     relaunches it, and a new Claude conversation answers it, remembering nothing. Setting
     `external_session_id` on the session (`PATCH`, 200) first did not bring `--resume` back.
   - **Seen without forcing it** (run 4). The runner went offline by itself about an hour into an
     idle chat, while its host stayed online. The next message brought it back.
   - **Inferred, not checked:** that natural restart also lost the conversation, because run 4 did
     not record its transcripts.
   - **Follow-up, both verified** (the reconnect run, below):
     - The hourly drop is Omnigent's runner idle watchdog (`runner.idle_timeout_s`, default
       3600 s), not a token.
     - Storing `--resume <claude session id>` in the session's `terminal_launch_args` makes every
       relaunch resume the same conversation, in the same Omni session.

## Verdicts
| # | Check | Verdict | Evidence in one line |
|---|---|---|---|
| 1 | Two hosts side by side under one home; stopping one leaves the other working | **FAIL as the code stands; PASS with two changes** | As today, host B exits ("A host daemon is already running…"). With its own data dir and name, both hosts, sessions and clones ran side by side (runs 4 to 7). Stopping one (`stop_session`, `killpg`, `stop_session_claude`) left 0 of its processes and the other chat working. |
| 2 | An idle session takes a second message and edits again, including after ≥ 65 min | **PASS as asked; FAIL for "keep steering" as the code is; PASS with the reconnect fix** | After 103 to 114 s idle, and after **66.0 min** idle (run 4), a message went busy → idle and edited `b.txt`. The runner had gone offline by 65 min, and a relaunched runner starts a **new** Claude conversation (runs 6 and 7: the code word was "unknown"). With `--resume` stored, the relaunch remembered it after a forced drop and after the natural drop at 75.6 min (reconnect run). |
| 3 | What the owner's sign-in expiry would stop | **The app's Omnigent calls; not the worker** | The worker and its host run on the Sandbox's own token (`client_id: databricks_service`), which rotated every ~30 min and still worked 71 min after create, past the creator token's `exp`. The runner's hourly drop is its idle watchdog: an owner-launched runner with the watchdog off was still online 23 min past its launching owner token's `exp`. A token with only the app's OBO scopes gets **403** from Omnigent (read and post) but can still exec in the Sandbox. |
| 4 | A second bundle to a PR branch | **Not live-checked** (by design) | A known code fix in #313 (`push_changes_via_git_data_api` parents on `base_sha` with `force: False`), tested there against a fake GitHub. Nothing was pushed to any GitHub repo. |
| 5 | A message to a BUSY session is queued and delivered; busy → idle holds; the latest reply can be read | **Delivery and busy → idle: PASS. Reply from the session API: FAIL. Reply from the Sandbox: PASS** | The post answered 202 while the turn ran. Claude got it once, mid-turn, and did both tasks in one busy period (runs 4 to 7). Runs 5 to 7 recorded it arriving as a `queued_command`. `/items` held only `resource_event` items. `extract_summary` on the transcript gave `done-slow\n\ndone-queued`. |
| + | Do exec polls keep a per-run Sandbox from idle-stopping? (asked during the run) | **Yes, exec counts; a bare idle host does not** (tested at a 180 s timeout, not at 250 min; no session was open) | An exec every 15 s kept it `RUNNING` for 355 s (24 samples). With no exec it was `STOPPING` between about 136 and 196 s after the last one, with the host connected. `inactivity_timeout` 0 with persistence off was accepted and read back as 0. |

## What the design must change, or decide
1. **Each run's host needs its own `OMNIGENT_DATA_DIR` and `OMNIGENT_HOST_NAME`.** Today
   `omni_host_env` gives every host `~/.omnigent`, and `_launch` names the host after the Sandbox id.
   The spike used `~/.partyfact/<run_id>/omni-data` (0700) and the name `<sandbox id>-run-b`.
   - Any directory of its own works.
   - pf-guard already protects `~/.omnigent` from agent writes. A per-run dir outside it needs the
     same rule, or it can sit under `~/.omnigent/`.
2. **Read "delivered" and "the worker's latest reply" from the Sandbox, not from Omnigent.** Use the
   run's own transcript (`~/.claude/projects/<slug of the run's repo>/`). That needs the app's Sandbox
   access: the secure-code credential, or OBO while the owner has a page open. In the #312
   contract, `WorkerMessageView.state` `delivered` means the prompt is in that transcript (a `user`
   record or a `queued_command`), not that it left Omnigent's `pending_inputs`. `worker_reply.text`
   is `extract_summary` of that transcript, and `ChatView.worker_busy` can still come from
   Omnigent's `status`.
3. **A message sent mid-turn joins the running turn**, so the idle after it covers both messages and
   one push covers both.
4. **Keep the runner up, and make every reconnect resume the same conversation** (both verified
   in the reconnect run; the recipe is under "Follow-up").
   - Give each run's host `runner.idle_timeout_s: 0`, through its own `OMNIGENT_CONFIG_HOME`.
   - After the first turn, `PATCH` the session's `terminal_launch_args` to add
     `--resume <claude session id>`.
5. **When the secure-code sign-in has expired, the app cannot reach the worker's Omnigent session**
   (OBO 403). The worker keeps running, and with the watchdog off its runner stays up too; only
   messages and status reads wait for the sign-in. If messaging should still work while the owner has a page
   open, the only path left is a Sandbox exec (OBO has `sandbox`) that posts from inside on the
   Sandbox's own token. That is an owner decision; it is not built or recommended here.
6. **A per-run Sandbox with an open chat lives only as long as the app's exec polls.** An idle host
   does not keep it awake. Create it with `inactivity_timeout` 0, which was accepted with
   persistence off; `SandboxSpec` refuses that today. Otherwise the chat ends one timeout after the
   polls stop, for example while the owner is signed out.
7. **A run joining a running Sandbox must not run `prepare_reused` as it is.** It starts with
   `REUSED_RESET_SH` (`kill -KILL -1`). The spike prepared both runs before any host started. The
   design already lists this; it was not re-tested.

## What ran
Each run used **one** `pf-spike-311-*` Sandbox (persistence off, idle timeout 3600 s), and each was
deleted in `finally`. The exception is the idle run: one Sandbox with a 180 s timeout, and then the
raw zero-timeout one. The cleanup gate passed every time, and none was left at the end.

| Run | Flags | What it gave |
|---|---|---|
| 1 | (first script) | Stopped at host B: refused under the same home, with the same name and then a new one. The log was lost; that is fixed. |
| 2 | | Stopped at `ug upgrade`: `ug_upgrade_lingering` (see "Pitfalls"). |
| 3 | | Host B refused as today, and its log was captured. With its own data dir but **the same name**, B came online and host A then answered **404**. |
| **4** | full (soak) | **The evidence run for checks 1, 2, 3 and 5 and the soak.** Sandbox `pf-spike-311-2b03df86d8-b7677a1667`, sessions A `3799973365894711` and B `3799973365894712`. 14 gates: no FAIL, 4 FINDING. |
| 5 | `--skip-soak` | The reviewed script end to end. The script itself recorded `pending_inputs`, the prompt record kinds and the hook-log counts. 13 gates, exit 0. |
| 6 | `--skip-soak --probe-relaunch` | The runner was ended and the next message relaunched it: a new transcript, no `--resume`, reply `unknown`. |
| 7 | `… --probe-resume-fix` | The same, after `PATCH {"external_session_id": <claude session uuid>}` (200, and the field set): still no `--resume`, and reply `unknown`. |
| reconnect | `--probe-reconnect --soak-minutes 73` | Three runs: A with the watchdog off, B with `--resume` stored, C launched on the Sandbox token. See "Follow-up". |
| idle | `--idle-probe 180` | An exec every 15 s, then none: it stopped one timeout after the last exec. Then a raw create with `inactivity_timeout` 0 and persistence off, deleted at once. |

**Command:**
`uv run --no-sync python scripts/spikes/open_chat_spike.py --profile 9cefok --out .factory/open-chat-spike-311`
(about 75 min). The flags are the ones above, plus `--probe-same-name`.

**The chain is production code wherever it exists:**
- `SdkSandboxClient`, then `sandbox.ug_upgrade`;
- `SandboxWorkerPreparer.harden` once (`shared_sandbox`), then `prepare_reused` for each run (the #290
  shared-Sandbox path; 5/5 preflight checks for both runs);
- one public clone per run (`partyfact-live-test`) at `~/.partyfact/<run_id>/repo`, on its own branch;
- `codaf_wrapper.py` uploaded to each run's work dir, and **`start_omni_host` run inside the Sandbox**
  (`HOST_START_PY`, which sets `OMNIGENT_DATA_DIR` in its environment for host B);
- `OmniSessions.host_online` and `open_session` (the pinned `claude-native-ui` bundle, a host-less
  create, then `POST /v1/hosts/<id>/runners` with `OMNI_LAUNCH_ARGS`);
- the wrapper's `message_event`, `_has_claude_terminal`, busy set, `stop_session_claude` and
  `extract_summary`.

The owner's side, which is the app's role, uses the profile's U2M token. It is `databricks-cli` with
`all-apis offline_access`, the same shape as the secure-code token, and it posts every message and
reads every status.

| Item | Value |
|---|---|
| omnigent (image) | `0.26.0.dev0+db.20261216.51550273`; the server reports `server_version` `0.27.0.dev0` |
| Claude Code / ug / image | 2.1.348 / 0.2.3 (read after `ug upgrade` in run 5) / Ubuntu 24.04.5 LTS |
| databricks-sdk | 0.178.0 |
| Timings (runs 4 to 7 and idle) | `ug upgrade` 13.8 to 17.7 s; `harden` 5.0 to 8.2 s; hosts online in 3.8 to 7.7 s; each session's runner ready in 5.2 to 8.2 s |

## Endpoints and fields
Every call goes to `https://<ws>/api/2.0/omnigent` and carries `Authorization: Bearer <owner
token>`, `X-Databricks-Org-Id: 7474645105283837` and `X-Databricks-Omnigent-Slice-Key: <that
session's host id>`.

| Call | Request | Answer (live) |
|---|---|---|
| Send a message, idle or busy | `POST /v1/sessions/{id}/events` `{"type":"message","data":{"role":"user","content":[{"type":"input_text","text":"…"}]}}` | **202** `{"queued": true, "pending_id": "pending_<32 hex>"}`, idle or busy alike |
| End the chat | `POST /v1/sessions/{id}/events` `{"type":"stop_session","data":{}}` | **202** `{"queued": false}` while the host is up. **503** once the session's host had been stopped. Just after the Sandbox delete it answered 503 (runs 5 to 7) or 202 (run 4) |
| Set the claude session id | `PATCH /v1/sessions/{id}` `{"external_session_id": "<uuid>"}` | **200**, and the field reads back, but a relaunch still did not resume (run 7) |
| Status | `GET /v1/sessions/{id}` | `status` (`idle` / `running`; the wrapper's busy set is `launching`, `running`, `waiting`), `runner_online`, `host_online`, `blocked_on`, `host_id`, `workspace`, `pending_inputs`, `dropped_pending_inputs`, `failed_inputs`, `external_session_id` (empty unless set), `items` (the snapshot nests `resource_id` under `data`), and 55 more keys (in `report.json`) |
| Items | `GET /v1/sessions/{id}/items?limit=1000` | `{"object", "data", "first_id", "last_id", "has_more"}`; `data` held only `resource_event` items, **no `message` items** |
| Host | `GET /v1/hosts/{host_id}` | `status` (`online` / `offline`), `name`; **404** once another host took its name |

- **"Delivered" is not in Omnigent.** In run 5 (recorded by the script), A's `pending_inputs` were
  `[A1, A2, A3]` after all three were answered, with `dropped_pending_inputs: 0` and
  `failed_inputs: []`. Omnigent settles a web message only when its forwarder mirrors the user
  message from Claude's transcript. The forwarder learns the transcript path only from its bridge
  hooks (`harnesses/claude_native/bridge.py` `read_transcript_path`).
- **The transcript is the source of truth.** It is
  `/home/sandbox-agent/.claude/projects/<claude_project_dir(repo)>/<uuid>.jsonl`, one per run's repo
  (a relaunched runner starts another). A message Claude took when it was idle is a
  `type: "user"` record with string `content`. One it took mid-turn is a `type: "attachment"` record
  with `attachment.type: "queued_command"`, `commandMode: "prompt"` and `prompt: <text>`. The latest
  reply is the last assistant text, which `codaf_wrapper.extract_summary` reads. All of it is
  agent-writable, so it is untrusted text.

## Follow-up: why the runner drops, and reconnecting to the same conversation
Asked after run 4: "a dropped worker should simply reconnect, and the conversation must not be
lost." The **reconnect run** used `--probe-reconnect --soak-minutes 73` on one Sandbox,
`pf-spike-311-d9fad39149-af2a3cf21e` (persistence off, deleted in `finally`). Three runs shared it,
each with its own host (its own `OMNIGENT_DATA_DIR` and name), session and clone. Each was told the
code word `ORCHID-7` (`MEMO`), then left idle and asked for it (`RECALL`).

| Run | How its runner was launched | Watchdog | Reconnect setup | Runner over 83 min | Final recall |
|---|---|---|---|---|---|
| A | by the owner (`OmniSessions.open_session`, as the app does) | **off**: `runner.idle_timeout_s: 0` | none | `runner_online: true` in all 15 samples, through **75.4 min idle**. Its launching owner token expired 60.0 min after create, and the runner was still up 23 min later (the last sample, at 83.3 min). | `ORCHID-7`, same claude and transcript |
| B | by the owner | default (3600 s) | `--resume <uuid>` stored | **forced drop**: recalled `ORCHID-7` (relaunched with `--resume`, same transcript). Then a **natural drop**: online at 55.2 min idle (sample 63.2), offline at 60.2 min idle (sample 68.2) | `ORCHID-7` after the natural drop, relaunched with `--resume` (75.6 min idle) |
| C | **on the Sandbox's own token**, from inside the Sandbox (`POST /v1/hosts/<id>/runners`, the token read the TOKEN_HELPER way, in a header only) | default | none | online at 56.5 min idle (sample 58.2), **offline at 61.5 min idle** (sample 63.2) | `unknown`: a new transcript, no `--resume` |

### 1. Why the runner drops after about an hour: its idle watchdog
**Verdict: Omnigent's runner inactivity watchdog, not a token.**
- **In the source** (`omnigent/runner/_entry.py`), the runner shuts itself down after
  `runner.idle_timeout_s` with no agent work. The default is `_DEFAULT_RUNNER_IDLE_TIMEOUT_S = 60 *
  60`, and `0` disables it. It is read from `$OMNIGENT_CONFIG_HOME/config.yaml`, else
  `~/.omnigent/config.yaml` (`_runner_config_path`).
  - `host/daily_restart.py` notes that Isaac's own omni sets it to a full day.
  - The host's daily restart is off for hosts with `OMNIGENT_HOST_ID` set, which includes ours.
- **The token hypothesis is refuted live.**
  - A was launched on the owner's 1 h token and, with the watchdog off, was still online 23 min
    past that token's `exp`.
  - C was launched on the Sandbox's own token and still dropped, about 61 min after its last
    activity.
  - B dropped about 60 min after its last turn.
  - In run 4, the drop came about 56 to 61 min after B3, which fits the same rule.

### 2. Reconnecting resumes the same conversation
**Verdict: yes, in the same Omni session**, with `--resume <claude session id>` stored in the
session's launch args.
- Every relaunch afterwards started claude with `--resume`: the one after B's runner was ended, and
  the one after its natural watchdog drop. Each continued the **same transcript file** and recalled
  the code word.
- Without it (C, and runs 6 and 7), a relaunch starts a new conversation.

### The recipe that worked
1. **The watchdog, per host.** Copy `~/.omnigent/config.yaml` (its top-level key here: `host`) to
   `<work>/omni-config/config.yaml` (0600, dir 0700) and append
   `runner:\n  idle_timeout_s: 0`. Start the host with `OMNIGENT_CONFIG_HOME=<work>/omni-config`
   next to its own `OMNIGENT_DATA_DIR` (both through `omni_host_env`'s environment). Runners get
   both: they are on Omnigent's runner-env allowlist (`host/connect.py`, "filesystem PATHS, not
   secrets"), unlike most env (#315). This keeps the chat from dropping on its own; it does not
   prevent other restarts.
2. **Reconnect into the same conversation.** After the session's first turn:
   1. Take the Claude session id: the uuid file name of the newest
      `~/.claude/projects/<claude_project_dir(repo)>/*.jsonl`. It is agent-writable, so check it is
      a uuid.
   2. Store it: `PATCH /v1/sessions/{id}` `{"terminal_launch_args": [*OMNI_LAUNCH_ARGS, "--resume",
      "<uuid>"]}` on the owner's token. It answered 200, and the snapshot's `terminal_launch_args`
      showed it.
   3. From then on, any message that relaunches the runner starts claude with `--resume <uuid>`, in
      the same cwd and data dir and under the same Omni session and link.
- **Not needed:** a new Omni session. The script keeps that as a fallback
  (`resume_in_new_session`), and it did not run.
- **Not tested:** `--continue` (it is cwd-scoped and would resume the newest conversation in the
  repo).
- **No effect:** `PATCH external_session_id` (run 7).

## Check 1: two hosts and two sessions in one Sandbox
- **As today: refused** (runs 3 to 7). Host B was started like host A, through `start_omni_host`
  (the same home and `~/.omnigent`, and the production name, the Sandbox id). Its process was gone at
  the 30 s check, and its log said: `Error: A host daemon is already running for this server
  (pid=… (omnigent, user sandbox-agent), target=https://…/api/2.0/omnigent?o=7474645105283837)`.
  - Host A stayed online.
  - In the source, the foreground host claims a record under `<data dir>/daemons/` and refuses a live
    duplicate (`cli.py` `_claim_foreground_daemon_record`, `_raise_live_daemon_conflict`).
  - Omnigent's own hint is "set OMNIGENT_DATA_DIR to a directory only you use to run your own host".
    `data_dir()` is `$OMNIGENT_DATA_DIR`, else `~/.omnigent`.
- **Its own data dir with the same name: the name is taken** (run 3). B came online in 3.9 s, and
  host A then answered **404** on `GET /v1/hosts/<A>`. In the source, hosts are keyed by (owner,
  name) as well as by id (`stores/host_store.py` `host_identity_taken`).
- **Its own data dir and its own name: both work** (runs 4 to 7).
  - Both first turns ran at the same time (run 4: 104.4 → 114.2 s and 104.4 → 115.9 s).
  - `a.txt` = `A1` exists only in A's clone, and `b.txt` = `B1` only in B's.
  - Each run had 8 processes: omnigent, 5 python3, its own `tmux: server` and claude. They are told
    apart by the `OMNIGENT_HOST_ID` in environ (the host and runner python processes) or by the work
    dir as cwd (tmux and claude).
- **Stopping one run.** The order was:
  1. the owner's `stop_session` on A (202);
  2. `killpg(host A, TERM)`;
  3. `codaf_wrapper.stop_session_claude(<A>/repo)`.

  The result (runs 4 to 7):
  - nothing with A's host id or work dir was left (0 processes), and A's host read `offline` at once
    and 20 s later;
  - B kept its 8 processes and the same claude pid, and its host stayed `online`;
  - B's next message went busy → idle and appended `B3`.
- **Per-run hook logs work in the shared Sandbox.** pf-guard and pf-judge wrote to each run's own run
  folder. The cause is not `CODAF_RUN_FOLDER`: Omnigent's runner env is an allowlist and drops it
  (#315, `shared-sandbox-315.md`). It is `pf_common.log_folder`'s fallback, the hook payload's cwd
  under `~/.partyfact/<run_id>/`. Run 5's counts, recorded by the script: A `pf-guard:Bash:allow` 3
  and `pf-judge:Bash:pass` 2; B 3 and 3.

## Check 2: more messages to an idle session, the soak, and a runner restart
- **A second message after idle** (runs 4 to 7). B was idle 103 to 114 s. B2
  then went idle → running → idle in one busy period, and `b.txt` became `B1\nB2`.
- **The soak** (run 4). B was left idle for **66.0 min** after B3, with a sample every 5 min:
  - the host stayed `online` in all 15 samples;
  - `runner_online` was `true` up to 60.1 min after create and **`false` at 65.1 and 70.1 min**,
    while the host stayed online.

  B4, posted 70.9 min after create, answered 202. The runner came back on its own (`runner_online`
  `true` at 71.1 min), the turn went idle → running → idle (4253.4 → 4264.8 s), and `b.txt` gained
  `B4-soak`.
- **A runner restart loses the conversation** (runs 6 and 7). The steps were:
  1. B was told a code word (`MEMO`: "Remember the code word ORCHID-7…", answered `noted`).
  2. Every process with B's `OMNIGENT_HOST_ID` except the host was ended (3 python3, including the
     runner). `runner_online` read `false`.
  3. `RECALL` asked for the word, and the runner relaunched by itself.

  The results:
  - a **second transcript file** appeared;
  - the new claude's argv had **no `--resume`**;
  - the reply was **`unknown`**.

  Run 7 first set `external_session_id` to the first transcript's uuid (`PATCH` 200, then read back
  as set), and the result was the same.
  - In the source (`harnesses/claude_native/main.py`, the cold-resume args), Omnigent resumes only
    from `external_session_id`, which its bridge hooks capture.
  - Why the host's relaunch ignored a set value was not traced.
  - Run 4's natural restart most likely went the same way, but that was not checked (that run did
    not record its transcript files). B4's task did not need memory, so the edit still landed.

## Check 3: the owner's sign-in
**From the code:**
- **Gate #6** (`gate/evaluator.py` check 6: `remaining_auth_ttl_seconds < wall_clock_limit_seconds`
  is `auth_runway`, fed by `worker/loop.py` with `broker.remaining_ttl_seconds()`) runs only when a
  run is dispatched. Nothing checks the sign-in after launch.
- **The worker's model calls** use `apiKeyHelper` = `TOKEN_HELPER`
  (`databricks auth describe --profile DEFAULT --sensitive …`), which is the Sandbox's own DEFAULT
  profile (`/run/lakebox/databrickscfg`). The Omnigent host uses the same profile.
- **The app's own calls** use the secure-code credential: Omnigent (`OmniSessions`, and in the
  design the message post and the status poll), the Sandbox API, and the run-folder read
  (`WorkspaceRunFolderReader`). Once that session ends, `BrokerCredentialProvider.access_token`
  raises `CredentialUnavailableError`.
- **The GitHub push** uses the in-memory GitHub token, not the Databricks sign-in. Reading the
  bundle to push does need the sign-in.

**Live:**
- **The Sandbox token.**
  - Claims: `aud, client_id, databricks_service, exp, iat, iss, jti, private_metadata, scope, sub`,
    with `client_id: databricks_service`, `scope: all-apis` and `sub` equal to the owner's.
  - Its first `iat` is the create second (run 4: the same second as the creator token; run 5: 1 s
    later), with a 1 h `exp`.
  - In run 4 it rotated at +30.2 and +60.2 min after create (iat 1797916131 → 1797917946 →
    1797919746). `scim/v2/Me` answered 200 in every sample. The B4 turn worked at 70.9 min, past the
    creator token's `exp` (60.0 min).
  - The create call carries only an access token, never the refresh token.
- **A token with only the app's OBO scopes** (`ai-gateway files genie sandbox sql
  workspace.workspace`, runs 4 to 7):
  - `GET /v1/sessions/<B>` **403**;
  - `POST /v1/sessions/<B>/events` **403**;
  - a Sandbox exec of `/bin/echo` worked (exit 0);
  - `workspace.get_status` of the run folder returned `DIRECTORY`.

  This token was the owner's `databricks-cli` token narrowed by token exchange, kept in memory. It is
  not the Apps proxy's `X-Forwarded-Access-Token`, which has another `client_id`. The scope checks
  should behave the same, but that is not verified.
- **What this shows, and what it doesn't.** The worker kept working past the creator token's expiry
  while the owner's OAuth grant was still live: the spike's own profile kept refreshing it.
  - Not tested: the grant ending or being revoked, which would sign out the owner's own CLI profile,
    so it is not safe to do.
  - Not tested: the Sandbox's 24 h per-start cap (a platform fact, AGENTS.md §6).

  So, when the owner's sign-in expires, the evidence says:
  - the worker's host and its Sandbox credential keep working (they hold no owner token, and the
    Sandbox token rotates on its own);
  - the session's runner going offline about an hour in is its idle watchdog, not the owner's token
    (see "Follow-up"). With the watchdog left on, only a new message brings the runner back, and
    only the secure-code credential can post one;
  - the app **can no longer message the worker or read its Omnigent status**;
  - the app can still reach the Sandbox and the run folder, but only through OBO while the owner has
    a page open (`OBO_POLICY` allows no background work).

## Check 5: a message to a busy session
- **The setup** (run 4; runs 5 to 7 the same). A2 asked for a 40 s Bash sleep, then `slow.txt`. A
  was `running` 10 s into it when A3 (create `queued.txt`) was posted at 129.0 s, and the post
  answered 202 `queued`.
- **Omnigent typed A3 into Claude's input at once.** Claude took it after the sleep's tool result,
  did both, and replied once. Run 5's record kinds, recorded by the script: A1 `user`
  05:53:52.486, A2 `user` 05:54:04.241, A3 **`queued_command`** 05:54:15.632 (posted 05:54:15).
- **One busy period**: run 4, 118.8 → 179.6 s, then `idle`, with no `blocked_on`. `slow.txt` =
  `slow` and `queued.txt` = `queued`. Claude recorded the prompts `[A1, A2, A3]`: A3 once, neither
  dropped nor duplicated.
- **The session API had no reply.** `/items` held 1 `resource_event`, with no assistant or user
  message.
- **The reply from the transcript** (`extract_summary`): run 5 `done-slow\n\ndone-queued`. Run 4's
  added a note that pf-guard had blocked a Bash write (below).

## The idle question: do exec polls count as activity?
The coordinator asked this during the run: does a per-run Sandbox idle-stop while its Omni session
sits idle, even though the app polls it with `exec` every ~15 s? An open chat should last until
Close or the 24 h cap.

**The test** (run "idle", `--idle-probe 180`, Sandbox `pf-spike-311-454959c19d-2fc4959d52`):
- a 180 s inactivity timeout, hardened as a real run;
- one Omnigent host online and idle, with **no session open**: a bare host, so what an idle open
  chat does is extrapolated from it;
- the state read with the control-plane `GET` (`client.get`).

| Phase | What touched the Sandbox | State |
|---|---|---|
| Polls | `exec /bin/true` every 15 s for 355 s (about 2 × the timeout) | `RUNNING` in all 24 samples |
| Quiet | nothing; the host stayed connected; `get` once a minute, starting about 15 s after the last exec | `RUNNING` at 60 s and 121 s, **`STOPPING` at 181 s** (so about 136 to 196 s after the last exec), and the host then `offline` |

**What it shows:**
- **An exec counts as activity**, and the inactivity clock runs from the last one.
- **An idle Omnigent host's tunnel does not count.** Neither does a `get` once a minute. (Omnigent's
  own keepalive, `host/_sandbox_keepalive.py`, is only for server-managed Sandboxes and Arca files,
  not a self-registered host.)
- **Not tested:** a 250-min timeout itself (the mechanism is presumed the same), and whether a busy
  turn with no exec counts (CPU or network inside).

**Zero.** A raw-SDK create with `inactivity_timeout` 0 and **persistence off** was accepted. It read
back as `idle_timeout_seconds` 0, `RUNNING`, and was deleted at once. #290 verified that 0 means no
idle stop on a persistent Sandbox; on an ephemeral one only acceptance was checked. PartyFact's
`SandboxSpec` refuses 0 without persistence today, so using it is a code change.

**For the design:**
- A per-run Sandbox with an open chat stays up only while the app keeps polling it with exec.
- The app stops polling when it is signed out (no background exec on OBO), during a redeploy (about
  4.5 min, `restart-recovery-267.md`) and while it is down.
- With a 250-min timeout, a redeploy gap is harmless. A signed-out stretch longer than the timeout
  stops the Sandbox, and with persistence off, the chat goes with it.
- Use `inactivity_timeout` 0 for a Sandbox with an open chat (accepted live), or accept that it ends
  after the timeout once polls stop. 0 leaves the 24 h cap and Close as the only ends.

## Pitfalls found live
- **One Omnigent host per data dir.** A second `omnigent host` for the same server under the same
  `~/.omnigent` exits with "A host daemon is already running for this server". Set
  `OMNIGENT_DATA_DIR` per host.
- **Host names are unique per owner.** A second host registering an existing name takes it, and the
  first host's `GET /v1/hosts/<id>` then answers 404. Give every host its own `OMNIGENT_HOST_NAME`
  (`^[a-z][a-z0-9-]{0,62}$`).
- **`pending_inputs` never clears** under `allowManagedHooksOnly: true`, even for messages Claude
  answered. Never read it as "not delivered yet".
- **A mid-turn message has no turn of its own.** It is a `queued_command` inside the running turn,
  so counting idles does not count messages.
- **`runner_online: false` with the host online is not a dead chat.** It is the runner's idle
  watchdog: 60 min with no agent work by default. The next message relaunches the runner, with a
  fresh Claude conversation unless `--resume <uuid>` is in the session's `terminal_launch_args`
  ("Follow-up").
- **`stop_session` once its host is gone usually answers 503** (and once answered 202 just after a
  Sandbox delete). End the session first if its state matters. The spike deletes first so that a
  second signal cannot leave a Sandbox behind.
- **`ug upgrade` can leave a process** (2 of 8 `ug upgrade` runs: run 2 failed on it, run 3 waited
  it out). `ug_upgrade` raised `ug_upgrade_lingering` about 15 s after create: `ug upgrade` had
  exited while a `ug`/`ucode` process was still running. Run 3 recorded which: the image's own boot
  `ug configure --profiles DEFAULT --agents claude,codex,pi … --use-pat` (pid 140) and a `ucode`
  child, still running from boot. Production fails that attempt the same way, which makes it a
  launch flake. The spike waits it out (up to 60 s) and records it.
- **pf-guard denied one Bash call as "judge unavailable (HookError)"** (run 4, A2's file write). The
  agent used the Write tool instead. It was one of A's 3 Bash calls in that run (read by hand from
  run 4's run folder before cleanup; B's 3 passed), and run 5, which the script recorded, had none.
  The cause was not traced (compare #250).
- **The host's start-up harness probes are short-lived processes** (`ucode`, `pi`, `claude -p`)
  carrying the host's `OMNIGENT_HOST_ID`. A process count taken right after a host starts includes
  them.
