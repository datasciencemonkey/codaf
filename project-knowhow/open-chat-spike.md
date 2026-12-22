# Open worker chats and two workers in one Sandbox: the spike (#311)

The live check before building the open-chat design
(`docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md`, PR #310). It ran on 9cefok on
2026-12-22. The script is `scripts/spikes/open_chat_spike.py`, and its pure helpers are tested in
`tests/test_open_chat_spike_311.py`. Reports land in `.factory/open-chat-spike-311*/report.json`,
which is git-ignored and redacted.

## Verdicts
| # | Check | Verdict | One line |
|---|---|---|---|
| 1 | Two hosts side by side under one home; stopping one leaves the other working | **FAIL as the code stands; PASS with two changes** | A second `omnigent host` under the same home exits at once with "A host daemon is already running for this server". With its own `OMNIGENT_DATA_DIR` **and** its own `OMNIGENT_HOST_NAME`, both hosts, sessions and clones ran side by side. Stopping one (its session, host and claude) left 0 of its processes and the other chat working. |
| 2 | An idle session takes a second message and edits again; and again after ≥ 65 min | **PASS** / soak: SOAK_VERDICT | Second message after 114 s idle: busy → idle, `b.txt` edited. SOAK_LINE |
| 3 | What the owner's sign-in expiry would stop | **The app's Omnigent calls, not the worker** | The worker runs on the Sandbox's own token (client `databricks_service`, `sub` = the owner), which SOAK_TOKEN_LINE. A token with only the app's OBO scopes gets **403** from Omnigent (read and post), but can still exec in the Sandbox and read the run folder. |
| 4 | A second bundle to a PR branch | **Not live-checked** (by design) | A known code fix in #313 (`push_changes_via_git_data_api` parents on `base_sha` with `force: False`), tested there against a fake GitHub. Nothing was pushed to any GitHub repo. |
| 5 | A message to a BUSY session is queued and delivered; busy → idle holds; the latest reply can be read | **Delivery and busy → idle: PASS. Reading the reply from the session API: FAIL** | `POST /v1/sessions/{id}/events` answered 202 while the turn was running. Claude got it once, mid-turn, and finished both tasks in one busy period. Omnigent's API has no reply text and never clears `pending_inputs` (the cost of `allowManagedHooksOnly: true`). The reply and the delivery can be read from the session's Claude transcript in the Sandbox. |

**What the design must change** (the evidence is below):
1. **Each run's host needs its own `OMNIGENT_DATA_DIR` and its own `OMNIGENT_HOST_NAME`.** Today
   `omni_host_env` gives every host `~/.omnigent` and `_launch` names it after the Sandbox id.
2. **"Delivered" and "the worker's latest reply" must be read from the Sandbox, not from Omnigent.**
   While `allowManagedHooksOnly: true` stays (the owner's secure choice, #217), Omnigent records no
   chat. Read the run's own Claude transcript instead (`~/.claude/projects/<slug of the run's repo>/`).
   That needs the app's Sandbox access, on the secure-code credential, or on OBO while the owner has
   the page open.
3. **A message sent mid-turn joins the running turn.** It does not start a turn of its own, so the
   idle after it ends both, and one push covers both.
4. **When the secure-code sign-in has expired, the app cannot reach the worker's Omnigent session.**
   The OBO token gets 403. The worker keeps running. If messaging should still work while the owner
   has the page open, the only path left is a Sandbox exec (OBO has `sandbox`) that posts from
   inside, on the Sandbox's own token. That is an owner decision; it is not built or recommended
   here.
5. **Joining a running Sandbox must not run `prepare_reused` as it is.** It starts with
   `REUSED_RESET_SH` (`kill -KILL -1`), so the spike prepared both runs before any host started. The
   design already lists this; it was not re-tested.

## What ran
- **Run 4 is the evidence run.** Sandbox `pf-spike-311-2b03df86d8-b7677a1667`, persistence off,
  idle timeout 3600 s, deleted in `finally`. Runs 1 to 3 each used one Sandbox of their own, and each
  was deleted (the cleanup gate passed every time):
  - runs 1 and 3 stopped at the second host and found the two host facts below;
  - run 2 stopped at `ug upgrade` (see "Pitfalls").
- **Command:**
  `uv run --no-sync python scripts/spikes/open_chat_spike.py --profile 9cefok --out .factory/open-chat-spike-311`
  `--skip-soak` skips the 66-minute wait, and `--probe-same-name` reproduces the host-name takeover.
- **The chain is production code wherever it exists:**
  - `SdkSandboxClient`;
  - `sandbox.ug_upgrade`;
  - `SandboxWorkerPreparer.harden` once (`shared_sandbox`), then `prepare_reused` for each run (the
    #290 shared-Sandbox path, with all 5 preflight checks passing for both runs);
  - one public clone per run (`partyfact-live-test`) at `~/.partyfact/<run_id>/repo`, on its own
    branch;
  - `codaf_wrapper.py` uploaded to each run's work dir, and **`start_omni_host` run inside the
    Sandbox** (`HOST_START_PY`);
  - `OmniSessions.host_online` and `open_session` (the pinned `claude-native-ui` bundle, host-less
    create, then `POST /v1/hosts/<id>/runners`, with `OMNI_LAUNCH_ARGS`);
  - `message_event`, the wrapper's `_has_claude_terminal` and busy set, `stop_session_claude` and
    `extract_summary`.
- **The owner's side** (the app's role): the profile's U2M token (`databricks-cli`,
  `all-apis offline_access`, the same shape as the secure-code token) posts every message and reads
  every status.

| Item | Value |
|---|---|
| omnigent (image) | `0.26.0.dev0+db.20261216.51550273`; the server reports `server_version` `0.27.0.dev0` |
| Claude Code | 2.1.348 |
| ug | 0.2.3 (`ug upgrade` took 17.7 s) |
| Image | Ubuntu 24.04.5 LTS |
| databricks-sdk | 0.178.0 |
| Hardening | `harden` 5.3 s; both `prepare_reused`, 5/5 preflight |
| Hosts online | A in 6.9 s; B (its own data dir and name) in 7.0 s |
| Sessions | A `3799973365894711`, B `3799973365894712`; each runner was ready in 7.5 to 8.2 s |

## Endpoints and fields
Every call carries `Authorization: Bearer <owner token>`, `X-Databricks-Org-Id: 7474645105283837` and
`X-Databricks-Omnigent-Slice-Key: <that session's host id>`, under
`https://<ws>/api/2.0/omnigent`.

| Call | Request | Answer (live) |
|---|---|---|
| Send a message (idle or busy) | `POST /v1/sessions/{id}/events` `{"type":"message","data":{"role":"user","content":[{"type":"input_text","text":"…"}]}}` | **202** `{"queued": true, "pending_id": "pending_<32 hex>"}`, idle or busy alike |
| End the chat | `POST /v1/sessions/{id}/events` `{"type":"stop_session","data":{}}` | **202** `{"queued": false}` |
| Status | `GET /v1/sessions/{id}` | `status` (`idle` / `running`; the wrapper's busy set is `launching`, `running`, `waiting`), `runner_online`, `host_online`, `blocked_on`, `host_id`, `workspace`, `pending_inputs`, `dropped_pending_inputs`, `failed_inputs`, `terminal_pending`, `last_task_error`, `items` (the snapshot nests `resource_id` under `data`) and 60 other keys (in `report.json`) |
| Items | `GET /v1/sessions/{id}/items?limit=1000` | `{"object", "data", "first_id", "last_id", "has_more"}`; here `data` held only `resource_event` items (1 or 2), **no `message` items** |
| Host | `GET /v1/hosts/{host_id}` | `status` (`online` / `offline`), `name`; **404** once another host took its name |

- **Delivered.** Under `allowManagedHooksOnly`, `pending_inputs` keeps every message ever sent: A
  held 3 (A1, A2, A3) and B held 3 (B1, B2, B3), with `dropped_pending_inputs: 0` and
  `failed_inputs: []`. Omnigent settles a web message only when its forwarder mirrors the user
  message from Claude's transcript, and the forwarder learns the transcript path from its bridge
  hooks (`harnesses/claude_native/bridge.py` `read_transcript_path`). So `pending_inputs` cannot
  tell the app that a message was delivered.
- **The transcript is the source of truth.** It is
  `/home/sandbox-agent/.claude/projects/<claude_project_dir(repo)>/<uuid>.jsonl`, one per run's repo,
  so two runs never share one. A message Claude took when it was idle is a `type: "user"` record with
  string `content` and `origin.kind: "human"`. One it took mid-turn is a `type: "attachment"` record
  with `attachment.type: "queued_command"`, `commandMode: "prompt"` and `prompt: <text>`. The latest
  reply is the last `type: "assistant"` text, which `codaf_wrapper.extract_summary` already reads.
  All of it is agent-writable, so it is untrusted text.

## Check 1: two hosts and two sessions in one Sandbox
- **As the code is today: refused.** Host B was started like host A, through `start_omni_host`
  (same home, `~/.omnigent`, and the production name, which is the Sandbox id). It exited within
  seconds, and its log said: `Error: A host daemon is already running for this server (pid=2195
  (omnigent, user sandbox-agent), target=https://…/api/2.0/omnigent?o=7474645105283837)`.
  - Omnigent allows one host daemon per server per data dir. The foreground host claims a record
    under `<data dir>/daemons/` and refuses a live duplicate (`cli.py`
    `_claim_foreground_daemon_record`, `_raise_live_daemon_conflict`).
  - Its own hint is "set OMNIGENT_DATA_DIR to a directory only you use to run your own host".
    `data_dir()` is `$OMNIGENT_DATA_DIR`, else `~/.omnigent`.
- **Its own data dir alone is not enough** (run 3). With `OMNIGENT_DATA_DIR=<work>/omni-data` but the
  same name, B came online in 3.9 s, and **host A then answered 404** on `GET /v1/hosts/<A>`.
  Omnigent keys hosts by (owner, name) as well as by id (`stores/host_store.py`
  `host_identity_taken`), so B's registration took the name.
- **With its own data dir and its own name, it works** (run 4). B was
  `<sandbox id>-run-b` with `OMNIGENT_DATA_DIR=~/.partyfact/<run B>/omni-data` (0700). Both hosts
  were online and stayed online.
  - Both first turns ran at the same time (104.4 → 114.2 s and 104.4 → 115.9 s).
  - `a.txt` = `A1` exists only in A's clone, and `b.txt` = `B1` only in B's.
  - Each run had 8 processes (omnigent, 5 python3, its own `tmux: server`, claude), told apart by the
    `OMNIGENT_HOST_ID` in each process's environ.
  - Omnigent gives each terminal its own tmux socket (`/tmp/omnigent-terminal-*/tmux.sock`), so the
    two runs share no tmux server.
- **Stopping one run.** The order was:
  1. the owner's `stop_session` on A (202);
  2. `killpg(host A, TERM)`;
  3. `codaf_wrapper.stop_session_claude(<A>/repo)`.

  The result:
  - A's host process was gone, and nothing with A's host id or A's work dir was left (0 processes).
  - A's host read `offline` at once and 20 s later.
  - B kept its 8 processes and the same claude pid (2912), and its host stayed `online`.
  - B's next message (B3) went busy → idle (253.4 → 260.5 s) and appended `B3`.
- **Per-run hook logs work in the shared Sandbox.** pf-guard and pf-judge wrote to each run's own run
  folder (`CODAF_RUN_FOLDER`, which `omni_host_env` sets per host).

## Check 2: a second message to an idle session, and the soak
- B was idle 114 s after its first turn. B2 then went idle → running → idle (232.0 → 240.0 s), in one
  busy period, and `b.txt` became `B1\nB2`.
- SOAK_DETAIL

## Check 3: the owner's sign-in
**From the code:**
- **Gate #6** (`BackgroundPolicy.auth_runway_ok`, called from `worker/loop.py` with
  `broker.remaining_ttl_seconds()`) checks only at dispatch that the secure-code session outlasts
  the wall-clock limit. Nothing checks it after launch.
- **The worker's model calls** use `apiKeyHelper` = `TOKEN_HELPER`
  (`databricks auth describe --profile DEFAULT --sensitive …`), which is the Sandbox's own DEFAULT
  profile (`/run/lakebox/databrickscfg`). The Omnigent host uses the same profile.
- **The app's own calls** use the secure-code credential: Omnigent (`OmniSessions`, and in the
  design the message post and the status poll), the Sandbox API, and the run-folder read
  (`WorkspaceRunFolderReader`). When the session ends, `BrokerCredentialProvider.access_token`
  raises `CredentialUnavailableError`.
- **The GitHub push** uses the in-memory GitHub token and does not depend on the Databricks
  sign-in. Reading the bundle to push does.

**Live:**
- **The Sandbox token** has claims `aud, client_id, databricks_service, exp, iat, iss, jti,
  private_metadata, scope, sub`, with `client_id: databricks_service`, `scope: all-apis`, `sub` equal
  to the owner's `sub`, and `scim/v2/Me` 200.
  - Its first token had **exactly the creator token's `iat` and `exp`** (1797916131 / 1797919731):
    it is minted from the create call's access token.
  - The create call carries only that access token, never the refresh token.
  - SOAK_TOKEN_DETAIL
- **A token with only the app's OBO scopes** (`ai-gateway files genie sandbox sql
  workspace.workspace`, made by exchanging the owner's token; it stayed in memory):
  - `GET /v1/sessions/<B>` **403**;
  - `POST /v1/sessions/<B>/events` **403**;
  - a Sandbox exec of `/bin/echo` worked (exit 0);
  - `workspace.get_status` of the run folder returned `DIRECTORY`.
- **Not tested:** revoking the owner's whole OAuth grant. That would sign out the owner's own CLI
  profile, so it is not safe.
- **So, when the owner's sign-in expires:**
  - the running worker is **not** stopped (it lives on its own credential until the Sandbox's 24 h
    cap);
  - the app **can no longer message the worker or read its Omnigent status**;
  - the app can still reach the Sandbox and the run folder, but only through OBO while the owner has
    a page open, and OBO_POLICY allows no background work.

## Check 5: a message to a busy session
- A2 asked for a 40 s Bash sleep, then `slow.txt`. A was `running` 10 s into it when A3 (create
  `queued.txt`) was posted at 129.0 s, and the post answered 202 `queued`.
- **Omnigent typed A3 into Claude's input at once.** The transcript has A3 as a `queued_command`
  attachment at 05:11:01.1. Claude took it after the sleep's tool result (05:11:34), did both, and
  replied once.
- **One busy period**: 118.8 → 179.6 s, then `idle`, with no `blocked_on`. `slow.txt` = `slow` and
  `queued.txt` = `queued`.
- Claude recorded the prompts `[A1, A2, A3]`: A3 once, neither dropped nor duplicated.
- **The session API had no reply.** `/items` held 1 `resource_event`, with no assistant or user
  message.
- **The reply from the transcript** (`extract_summary`) was `done-slow\n\ndone-queued\n\n(The
  pf-guard hook blocked my Bash write with "judge unavailable", so I created both files with the
  Write tool instead. …)`.

## Pitfalls found live
- **One Omnigent host per data dir.** A second `omnigent host` for the same server under the same
  `~/.omnigent` exits with "A host daemon is already running for this server". Set
  `OMNIGENT_DATA_DIR` per host.
- **Host names are unique per owner.** A second host registering an existing name takes it, and the
  first host's `GET /v1/hosts/<id>` answers 404. Give every host its own `OMNIGENT_HOST_NAME`
  (`^[a-z][a-z0-9-]{0,62}$`).
- **`pending_inputs` never clears** under `allowManagedHooksOnly: true`, even for messages Claude
  answered. Never read it as "not delivered yet".
- **A mid-turn message has no turn of its own.** It is a `queued_command` inside the running turn,
  so counting idles does not count messages.
- **`ug upgrade` can leave a process** (run 2, 1 of 4 creates). `ug_upgrade` raised
  `ug_upgrade_lingering` about 15 s after create: `ug upgrade` had exited while a `ug`/`ucode`
  process was still running. Production fails that attempt the same way. The spike now waits it out
  (up to 60 s) and records it.
- **pf-guard denied one Bash call as "judge unavailable (HookError)"** in run A (A2's file write).
  The agent used the Write tool instead. It was one of A's 3 Bash calls (B's 3 all passed), and the
  cause was not traced here (compare #250).
- **The host's start-up harness probes are transient processes** (`ucode`, `pi`, `claude -p`) that
  carry the host's `OMNIGENT_HOST_ID`. A process count taken right after a host starts includes them.
