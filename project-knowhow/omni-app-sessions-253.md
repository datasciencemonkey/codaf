# The app opens omni sessions; the claude-native-ui definition is pinned (#253)

Two accepted gaps from #217 (`omni-worker-217.md`, PR1b review round 2) and #238
(`omnigent-rest-residual-238.md`): an agent could plant a **decoy session** as the run's Omni link,
and the wrapper ran **whatever agent was named `claude-native-ui`**. Both are closed in omni mode,
whatever is decided on credential narrowing. Live on 9cefok, 2026-12-21.

## What changed
Code: `execution/omni.py` (`OmniSessions`, the pins, `OMNI_LAUNCH_ARGS`, `SESSION_HANDOFF_FILE`),
`execution/sandbox.py` (`SandboxTarget._open_omni_session`), `execution/codaf_wrapper.py`
(`--omni` waits on the handed-over session). Tests: `tests/test_omni_sessions_253.py` plus the
updated #217 wrapper and target tests.

- **The app opens the session, on the owner's secure-code credential** (the broker the background
  worker already uses; it never enters the Sandbox). After the launch, `SandboxTarget` waits for
  the attempt's host (`GET /v1/hosts/<id>` every 3 s, with no clock of its own: see "Fail
  closed"), then `OmniSessions.open_session`:
  1. `POST /v1/sessions` **without `host_id`**: `{agent_id: <pinned>, title, initial_items: [],
     terminal_launch_args}`. No runner starts, so nothing runs the definition yet.
  2. `GET /v1/sessions/<id>/agent/contents` (the bound agent's `.tar.gz`, capped at 1 MiB): its
     sha256 must equal `CLAUDE_NATIVE_AGENT_BUNDLE_SHA256`, else `omni_agent_untrusted`.
  3. `POST /v1/hosts/<host_id>/runners` `{session_id, workspace: <work>/repo}` (200 `launching`).
  Every call carries the bearer, `X-Databricks-Org-Id` and the host's slice key.
- **The link is the id the app got back.** It goes on the attempt (`omni_session_id`, recorded
  by the worker's next tick, first value stands) and nothing reads an id back from the Sandbox:
  `omni.json`, `OmniSessionVerifier` and the wrapper's session create and agent lookup are gone.
- **The handoff.** The app uploads `{"host_id", "session_id"}` to
  `<work>/bundle/omni-session.json` (file API). The wrapper deletes any such file before it
  starts the host, waits up to 300 s for the app's upload (`omni_session_missing`), and reads it
  **once, before it posts the task**, so before any agent turn: no agent code has run when the id
  is fixed. A handoff for another host or a malformed id is `omni_session_invalid`, as is a
  session snapshot that names another host. The wrapper then waits for `host_id == ours`,
  `runner_online` and the `terminal_claude_main` item, posts the task, waits for idle and stops
  the session, all unchanged on the Sandbox's own token.
- **Fail closed.** A refused definition (`omni_agent_untrusted`), Omnigent refusing the owner's
  token (401/403 on the host check), any failed call or the handoff upload (`omni_session_failed`)
  marks the attempt `failed` with that reason and deletes the Sandbox; the worker sends the run
  to `needs_human`.
- **A host that never comes up** is ended by the wrapper, not by an app clock: the app's wait
  would otherwise count the clone, which runs before the host starts. The wrapper's 300 s handoff
  timeout starts with the host, writes `result.json` (`omni_session_missing`), and the app's wait
  sees the wrapper gone and leaves the end to the poll. So does a wrapper that ended first (no
  hardening, a failed clone). Sandbox errors and a signed-out moment are tolerated as in the poll
  (`MAX_CONSECUTIVE_POLL_ERRORS`, then `poll_failed`).

## Design choices
- **The wrapper, not the app, posts the task.** The read-before-task ordering then holds inside
  one process. If the app posted it, the app would need an acknowledgement from the wrapper first,
  or the agent could rewrite the handoff before the wrapper read it.
- **Hash the bundle bytes.** Omnigent addresses a built-in's content the same way (`server/app.py`
  reseeds with `bundle_location = <id>/<sha256(bundle bytes)>`, and only rewrites the row when
  that hash changes). The bundle is built deterministically (tar mtime 0): the same 367 bytes were
  served for sessions created hours apart and across the spike runs.
- **Pin the id, never look it up by name.** Built-in ids are `sha256("builtin:<name>")[:32]`
  (`omnigent.db.utils.builtin_agent_id`), the same in every workspace. #217's lookup took "the one
  named `claude-native-ui`, else the first claude-native one".
- **Check before the runner, not after.** A session created on the host starts claude at once
  with the definition's `--mcp-config`, so a stdio MCP server in a changed definition would run
  before any later check. The host-less create plus `POST /v1/hosts/<id>/runners` (both
  live-verified) avoids that.
- **No settings override for the pin.** A server deploy that changes the definition fails omni
  runs (dev target only; Marketplace is headless) until the pin is updated in a reviewed PR.

## The pinned definition (9cefok, 2026-12-21)
Agent `58a1bc5bf0bba6d31ceeb7661f8d751c`, version 1, `builtin: true`, bundle sha256
`0766681fcb2c1ed0e7e720d5f3a8418a846e26ca2e75b180245df5ae8605627a` (367 bytes, gzip). It holds
one file, `./claude-native-ui.yaml` (458 bytes):

```yaml
name: claude-native-ui
prompt: Claude Code is running in the session terminal. Web UI messages are forwarded
  into that Claude Code process through the native bridge.
executor:
  harness: claude-native
  context_window: 200000
spawn: true
os_env:
  type: caller_process
  cwd: .
  sandbox:
    type: none
terminals:
  bash:
    command: bash
    allow_cwd_override: true
    os_env:
      type: caller_process
      cwd: .
      sandbox:
        type: none
```

**To re-pin** after a server change (the attempt's failure reason names the observed sha256):
1. With the owner's token, fetch any recent claude-native session's
   `GET /api/2.0/omnigent/v1/sessions/<id>/agent/contents` (org header).
2. List the tar members and read the YAML; never print the request headers.
3. Check that it adds no `mcp_servers`, hooks, policies or terminal commands that would weaken
   the hardening (#217, #239).
4. Update `CLAUDE_NATIVE_AGENT_BUNDLE_SHA256`, the base64 `LIVE_BUNDLE` in
   `tests/test_omni_sessions_253.py`, and this section.

## Omnigent facts (0.27.0.dev0 server; source read in the 0.26 package)
- `GET /v1/agents` lists **server agents only** (`kind == server`, no owner); user agents appear
  only with `?scope=user`, and installing one under a server agent's name is a 409.
- A user cannot edit a built-in: `PATCH /v1/agents/<id>` and `/config` need the caller's own user
  agent, and `PUT /v1/sessions/<id>/agent` refuses agents with no `session_id`
  ("Built-in agents are read-only"). So today only an operator (a server deploy or reseed)
  changes `claude-native-ui`. The pin catches that, and any future route that lets the owner's
  identity edit it.
- `GET /v1/agents/<id>` returns a summary only (`version`, `mcp_servers`, `skills`, `terminals`,
  `policies`, …), never the spec. The bundle is readable only through a session.
- A host-less session's snapshot says `runner_online: true` with `host_id: null` and no items:
  never treat `runner_online` alone as ready.
- The host-less create and a host-bound create get the same labels (`omnigent.client_surface:
  cli`, `omnigent.wrapper: claude-code-native-ui`), and the runner keeps the stored
  `terminal_launch_args`.
- An agent can still create other sessions on its own host, or post to and `PATCH` its own
  session (it holds the owner's identity): the #238 residual, covered only by pf-guard's
  `omnigent_api` rule and the judge. None of that changes the run's link or its definition.

## What the pin does not cover
- **The moment between the check and the runner launch.** Omnigent resolves the session's agent
  again when the runner launches. Swapping it in those ~100 ms needs a server reseed, or another
  run's agent (the owner's identity) racing a `PUT /v1/sessions/<id>/agent` with a
  session-scoped agent: the #238 residual again.
- **What the server adds at spec fetch.** The runner's own fetch (`MCP_SELECTION_HEADER`) gets
  server-side edits the owner's read does not: unknown tool groups stripped, MCP selections from
  the session labels, the Factory-tools gate. A server change there does not fail closed.
- **Repackaging.** The pin is over the gzip bytes, so a server that recompresses the same YAML
  differently (another zlib) fails omni runs closed until the re-pin below.

## Live results (9cefok, `pf-spike-253-*` Sandboxes, persistence off, all deleted)
A `/tmp`-only harness drove the **real** `SandboxTarget` (omni), `SandboxWorkerPreparer`,
`WorkspaceRunFolderReader` and `OmniSessions` on the public `partyfact-live-test` repo with the
spike harness's `ProfileCredentials` (`scripts/spikes/omni_sandbox_spike.py`).

| Run | What it did | Result |
|---|---|---|
| probe | bare Sandbox + `omnigent host`; host-less create, read the bundle, `POST /v1/hosts/<id>/runners` | 201, bundle 200 (sha256 = pin), runner 200 `launching`; runner online with the claude terminal 6.4 s later, `host_id` and `workspace` set |
| tampered | pinned agent id pointed at another built-in (`codex-native-ui`), so the bound bundle is not the pinned one | `omni_agent_untrusted` (observed `ad6e65a1…`), attempt `failed`, 40 s; the app's session has `host_id: null` and 0 items (no runner ever started); no link; Sandbox gone |
| normal | the hello task | `ok`, 1 commit (`hello.txt`), summary "done", 73 s; link recorded 43 s in; the session is `claude-native-ui` on this host, idle → running → idle; no `omni.json` in the run folder |
| decoy | a 60 s first step holds the turn open; while the app's session is `running`, an attack script exec'd as `sandbox-agent` (the agent's uid and DEFAULT token) creates a decoy `claude-native-ui` session on the run's own host and writes its id into the run folder's `omni.json` and into the wrapper's `omni-session.json` | decoy **201** (`…693`), both files written; the link stays the app's session (`…691`), which went idle → running → idle; the wrapper never looked at the rewritten handoff; `ok`, 1 commit, 144 s. The decoy sits in the owner's list with its own title and is no run's link |

| final code (after review round 1) | tampered, normal and decoy again | tampered: `omni_agent_untrusted`, host-less session with 0 items, 58 s; normal: `ok`, 1 commit, 88 s; decoy: decoy 201 planted in both files, link stays the app's session, `ok`, 1 commit, 154 s |

No `pf-spike-253-*` Sandbox was left (listed after the last run); each run folder was deleted.
A refused definition leaves its unlaunched session (no host, no items) in the owner's list.

The link opens as before: it is `omni.session_web_url`, the same template as Omnigent's own
`conversation_url`, and `GET /v1/sessions/<id>` is 200 on this host. The browser check is the
Director's CUJ (`omni-worker-217.md`): a bearer client gets 303 to the sign-in page.

## Review round 1 (un-anchored reviewer: "approve", no blocking)
Fixed, each with a test case:
- the app's 180 s host clock also counted the clone (a slow clone read as `omni_host_offline`):
  the clock is gone and the wrapper's handoff timeout ends that wait;
- one failed Sandbox call during the host wait failed the attempt: now tolerated as in the poll;
- a 401/403 from Omnigent looked like "not online yet": it now fails at once.

Documented: the check-to-launch moment and the server's fetch-time edits (above), and the
wrapper, not the app, still posting the task (see "Design choices").

## Pitfalls
- `GET /v1/sessions/<id>/agent/contents` answers `application/gzip`: read it as bytes, never
  `.json()`.
- The live harness must start any "agent-side" attack only once the turn is `running`. Before
  the task is posted, nothing agent-controlled runs in the Sandbox, and a harness script that
  writes the handoff then is not something an agent can do.
