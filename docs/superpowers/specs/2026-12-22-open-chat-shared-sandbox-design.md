# Open worker chats, messaging the worker, and a shared Sandbox

Date: 2026-12-22. Status: approved by the owner (2026-12-22).

## Intent

Today a run's worker (its Omni session) is stopped as soon as its task turn goes idle. The
work is packaged, the app opens the PR, and the Omni link becomes read-only history. The owner
wants to keep steering a worker after its first PR without starting over: **the chat stays
alive until the owner closes the run in the app.**

As a consequence, Sandboxes stay up longer. The owner does not want new runs to queue behind
an open chat. Instead, a new run can work **in the same Sandbox, in its own folder, as its own
Omni session (its own worker)**, behind a setting: **"Prefer same Sandbox when available"**.

## Goals

1. After the task, the run's Omni session stays live, in the same session, folder and branch,
   with every guardrail still on. The owner keeps chatting in Omni.
2. **Changes made in the open chat reach the PR automatically** (owner decision). Each time the
   worker finishes a reply that changed files, the app pushes the new commits to the same PR
   branch, so the PR is always current.
3. **Close** on the run ends the chat. The app makes a final push, stops that run's worker, and
   deletes the run's own Sandbox or frees its place in the shared one. Archiving a run closes
   it first.
4. A new global switch, **"Prefer same Sandbox when available"**:
   - **On:** a new run joins the owner's PartyFact Sandbox while it is available. The run gets
     its own folder, branch, Omni host and Omni session there. Otherwise the run gets its own
     new Sandbox (deleted when that run closes). **It never waits for another run.**
   - **Off:** a new Sandbox for each run, as today (the default).
   - The existing Sandbox list and its Delete button stay.
5. One Omni session = one worker = one folder (owner decision, approach 1 below). Closing one
   run never touches another run's worker, even when they share a Sandbox.
6. **Message the worker from PartyFact** (owner, 2026-12-22). Next to the worker on the Floor
   (the working run with its conveyor, and the open-chat row) there is a small **"Message the
   worker"** bubble. The owner types feedback or more input. The app posts it to that run's Omni
   session as the owner, the same way the task message is sent today
   (`POST /v1/sessions/{id}/events`). The owner can keep sending, while the worker is busy (the
   message is queued for it) or idle (it starts a new turn). The bubble shows the message as
   sent or delivered, and the worker's latest reply in one or two lines. The full conversation
   stays in Omni.

7. **A human summary of each update** (owner, 2026-12-22) at the top of the run's console, one
   per update, with the newest on top and older ones collapsed:
   ```
   Done     Added retries to the Genie client. 3 files changed, tests pass.
   You      Set GENIE_RETRIES before merging.
   Matters  ⚠ Updates a dependency (httpx 0.27 → 0.28) · ⚠ Adds migration 191
   ```
   - **Done** and **You** come from the worker, which writes `summary.json` with each update.
   - **Matters** is computed by the app from the bundle it checks and pushes: changed
     dependencies or lockfiles, migrations, CI files, deletions, blocked commands. It is never
     taken from the worker's word. Otherwise it says "Nothing risky." There is no extra model
     call.
   - The PR body is unchanged for now. Putting the summary there is architecture-review
     recommendation #2, and the owner hasn't asked for it.
8. **Status chart** (owner, 2026-12-22): a separate design track, mocked by a design agent on
   the fakes before it is built. At the top of the Floor it shows today's numbers (in work,
   needs you, done) plus a 7-day "done per day" trend, and the same, smaller, in each repo's
   lane. It is not part of this design's build order.

## Non-goals (for this design)

- **Approving a blocked command without ending the chat.** While a chat is open, a blocked call
  is still denied, and the worker is told no and carries on. The blocked call is recorded on the
  run. Approving it in place (app-signed approvals verified by pf-guard) is a later design.
  Before the first PR, today's flow stays: an attempt that ends awaiting the owner's decisions
  resumes in a new Sandbox and session.
- A full chat transcript of the worker inside PartyFact (#218, deferred). PartyFact only has the
  message bubble and the latest reply. The full conversation is in Omni.
- Isolating runs that share a Sandbox from each other with separate Linux users (approach 3,
  rejected).
- Narrowing the Sandbox token (#238, deferred by the owner).
- Restyling. Function first; the new states reuse today's row anatomy (#299).

## Anti-goals: these would make it a failure even if it "works"

- An edit made in the open chat that silently never reaches the PR, or a PR that shows changes
  the owner never saw in the chat.
- Closing, finishing or starting one run kills, resets or changes another run's worker, folder,
  skills or chat.
- An open chat that quietly dies (Sandbox cap, app redeploy, expired sign-in) with no reason
  shown on the run.
- A shared Sandbox that weakens the guardrails: hooks off, sudo back without re-hardening, or
  a run starting without `hardening_present()` passing.
- New runs held "waiting for Sandbox" because a chat is open.
- A message sent from the bubble that silently never reaches the worker, or that reaches the
  wrong run's worker.

## How it works today (what this changes)

- `codaf_wrapper.py` `run_omni_session`: starts the host, waits for the app's session handoff,
  sends the task, waits busy → idle, then **stops the host and the session's claude**
  (`stop_session_claude`), bundles (`wip.bundle`), and writes `result.json` last.
- `sandbox.py` `_wait_for_result` polls the run folder
  (`/Workspace/Users/<u>/.partyfact/runs/<id>/`) for `result.json` plus the worker's exit. The
  worker loop then publishes (`github_publisher.publish_run`: bundle checked against base, ticket
  and allowed paths, push, PR), then deletes the Sandbox, or ends the run in a reused one
  (`_end_in_reused`).
- Reusable Sandboxes (`execution/reusable.py`, #290/#296): mode `new_each_run` | `reuse`
  (`SandboxSettingsView.mode`, `sandbox_name`). **Runs in a reused Sandbox go one at a time**
  (`BUSY_RUN_STATES`), and the run waits (`waiting_for_sandbox`, #299 held caption).
  `REUSED_RESET_SH` starts with `kill -KILL -1` (**every process of the uid**), clears Python's
  user site and Codex's global instructions and, at `start`, empties the skill dirs. All of this
  assumes one run at a time and must change for sharing.
- Restart recovery (`worker/loop.py`, #275): on leader start, in-flight runs
  (dispatched/running/publishing) fail as `app_restarted`.
- GitHub tokens are in memory only, so every app restart disconnects GitHub.

## Approaches considered (owner picked 1)

1. **One Omni host and session per run, inside the shared Sandbox (picked).** Each run keeps
   today's per-attempt host (its own `OMNIGENT_HOST_ID`), its own session and its own folder.
   Closing a run stops only that run's processes. It is closest to today's code, and every chat
   is independent. It costs some memory per run, and two hosts under one home must be confirmed
   to coexist.
2. **One shared host per Sandbox, one session per run.** Fewer processes, but a host crash or
   restart takes every open chat in that Sandbox with it.
3. **A separate Linux user per run.** Runs can't read each other's folders, but the users must
   be made while root is still available (before sudo is removed), with re-hardening per user
   on restart. Much more work.

## Decided rules

**Open chat**
- The chat opens when the first task ends without failing, whether it shipped a PR or found no
  changes (my call: "no changes" can still be steered). A failed run closes the chat, as today.
- The first task keeps its 240-minute limit. After it, the chat lives until Close, or until the
  Sandbox's 24 h per-start platform cap, whichever comes first.
- **Automatic push:** each time the session goes busy → idle and the branch has new commits
  (uncommitted work is committed as today's WIP commit), the app pushes to the same head branch
  and the same PR, through the same bundle check as the first publish. No new PR is opened. A
  push that fails the check is shown on the run with its reason, and the chat stays open.
- If no PR exists yet ("no changes" first), the first push that has changes opens the PR.
- **Publisher change:** `push_changes_via_git_data_api` parents every commit on `base_sha` with
  `force: False`, so a second push is rejected. Later pushes must parent on the last pushed head.
- **PR merged while the chat is open** (owner decision): the next change opens a new follow-up
  PR from a fresh branch based on the new default-branch head, and the chat continues. If the
  PR was closed without merging, pushes stop and the run says why.
- **PR branch changed on GitHub** (a review suggestion committed, "Update branch"): never
  overwrite it. The push is held with "The PR changed on GitHub. Ask the worker to pull it in."
  The worker can fetch from the public origin.
- **Close mid-turn:**
  - it asks for confirmation, stops the turn and pushes only what existed at the last
    finished reply;
  - an automatic close (24 h cap, Sandbox stopped) loses only mid-turn work (accepted).
- **Gate:**
  - open chats count toward the daily spend cap (chat spend is added to `runs.usd_spent`);
  - they don't count toward factory concurrency;
  - an overlap with an open chat's files warns on the new run but doesn't hold it.
- **Close** (owner action on the run, and on its row): final push of anything new, then stop
  that run's host and claude, then delete the run's own Sandbox or free its place in the shared
  one. The Omni link then shows the read-only transcript, as today.
- Archiving an open run closes it first.
- The chat closes by itself, with the reason shown on the run, when:
  - the Sandbox hits its 24 h cap or is stopped;
  - the worker dies;
  - the owner deletes the shared Sandbox (Delete warns first that it closes N open chats).
- **App restarts and redeploys leave open chats running.** Open chats are not in-flight runs
  for restart recovery, so they must not be failed as `app_restarted`. The new leader re-attaches
  and keeps watching. Pushes wait while GitHub is disconnected, and the run says "Reconnect
  GitHub to update the PR".
- Sign-in expiry: if the owner's expired Databricks sign-in stops the worker or the push, the
  run warns before it happens ("Sign in again to keep this chat open"). If the chat still
  can't go on, it closes with that reason.

**Shared Sandbox ("Prefer same Sandbox when available")**
- The switch replaces the "new each run / reuse" choice in the UI: on = reuse the selected
  PartyFact Sandbox, off = new each run. The picker of which PartyFact Sandbox, Create and
  Delete stay. Contract changes are additive (`check_contract_compat.py`).
- "Available" means all of these:
  - the Sandbox is `ready` and running;
  - it has fewer than **4** active runs (open chats included; my call);
  - it has at least the run's wall-clock limit (240 min) left before its 24 h cap;
  - it isn't being created or restarted.
  Otherwise the run gets its own new Sandbox, deleted when that run closes.
- A stopped shared Sandbox is restarted and re-hardened by the next run, as today. A restart
  ends every chat that was in it, and those runs close with the reason.
- **Per-run, never per-Sandbox, cleanup when other runs are present:**
  - ending a run kills only that run's processes (its host, its claude, their children);
  - `kill -KILL -1` and clearing the user site are only allowed when no other run is active
    there;
  - a joining run must not reset, kill or re-unpack anything another active run uses (skills,
    user site, home config).
- Every run, joining or not, still passes `hardening_present()` before its host starts. A run
  joining a running Sandbox skips the restart-time reset but keeps every other check.
- **New pf-guard rule (it does not exist today):** Write/Edit outside the run's own repo folder,
  its own run folder and a per-run tmp is denied, and a shell command that names another run's
  folder is denied. pf-guard identifies the run from env that the wrapper sets when it starts
  the host, never from the cwd, which the agent controls.
- Accepted residual, the same kind the owner accepted for reuse: runs sharing a Sandbox share a
  uid, so a script one worker writes and runs could still touch another run's folder. Bash
  cannot be fully confined. Each push goes through that run's own bundle check, so any such
  change shows in its own PR's diff.
- **Guardrail drift:** a redeploy that changes the hook or bootstrap files marks the shared
  Sandbox `drifted`. While it has open chats, it counts as not available:
  - new runs get their own Sandbox;
  - it is re-hardened (restart) only once it is empty;
  - open chats keep the guardrails they started with until they close.
- Exposure note: a worker with the owner's all-apis token can now live up to 24 h, not ≤4 h.

**UI (function first, today's row style)**
- A run whose chat is open shows **Shipped · chat open** (or **No changes · chat open**), plus
  **Chat in Omni ↗** (live link), **Close**, and "PR updated hh:mm" in its feed.
- After Close, today's shipped row with "Open in Omni ↗" (read-only).
- **Message bubble:**
  - It appears next to the worker on a working run and on a chat-open run, and is gone once
    closed.
  - It has one text box and Send. Below it: the message sent with a sent/delivered state, and
    the worker's latest reply (clipped, with "More in Omni ↗").
  - Every message is recorded on the run (who sent it, when, and its text) as an audit record,
    without tokens.
  - Messages count as owner input. They don't turn off any guardrail, and a blocked call is
    still blocked.
  - The bubble is disabled, with the reason, when the worker isn't reachable (starting,
    closed, or Omni unreachable).
- Settings: the switch, with one line under it: "New runs join this Sandbox when there's room,
  each in its own folder. Otherwise they get their own."
- The "waiting for Sandbox: busy" hold no longer happens for a busy shared Sandbox.

## First step: a spike on 9cefok (dev workspace)

Before building, confirm on `--profile 9cefok`, with a `pf-spike-*` Sandbox that has persistence
off and is deleted in `finally`:
1. Two `omnigent host` processes with different host ids run side by side under one home, each
   with its own session, and stopping one leaves the other working.
2. A session left idle after its first turn takes a second message and edits again; check it
   for at least 65 minutes (Sandbox JWT rotation).
3. Whether the owner's Databricks sign-in expiring stops a running worker or the app's push.
4. Pushing a second bundle to an existing PR branch fast-forwards the PR.
5. A message the app posts to a busy session is queued and delivered (not dropped, and not
   breaking the turn's busy → idle detection), and the worker's latest reply can be read from
   the session.

If any of these fails, stop and bring it to the owner.

## Left to the builder

- Contract names and shapes (run view chat fields, close route, events, setting field), as
  long as they're additive.
- How a message is delivered and confirmed (an Omni session event and its acknowledgement)
  and how the latest reply is read, provided it uses only the run's own session id.
- How the app learns of each later idle (a sequence of result files, an events file, or polling
  the Omni session), and how it re-attaches after a restart.
- Where skills live so concurrent runs can't change each other's (shared and only refreshed
  when the Sandbox is empty, or per run).
- How a run's processes are found and ended (the cwd match in `session_claude_pids` is the
  precedent).
- How the work splits into PRs across the contract, backend and frontend lanes.
