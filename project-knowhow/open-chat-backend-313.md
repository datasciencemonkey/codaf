# Open worker chats, backend (#313)

The backend for `docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md` (open
chat only; messages are #314, the shared Sandbox is #315). Built against stubs while the #311
spike checks that an idle Omni session takes a second message and survives 65 minutes.

## The pieces
- **Wrapper** (`codaf_wrapper.py`). An omni manifest carries `chat`, so `run_omni_session`
  keeps the host and session (`LiveSession`) after a first task that ended cleanly (`ok` or
  `no_commits`). It still writes `result.json` (with `"chat": "open"`) for the first publish,
  then `chat_loop` watches the session. Each later busy → idle makes a WIP commit of any
  uncommitted work. When the branch moved, it writes one update: the full `base..branch`
  bundle `chat/update-<n>.bundle`, then `chat/update.json` last. A reply too quick to be seen
  busy still counts when the branch head moved. It ends on `close.json` (the app's, in the
  bundle dir), the host exiting, the runner going offline (since #332 an idle chat whose runner
  went away stays open for the owner's next message: `reconnect-resume-332.md`), the session
  going non-idle and non-busy (failed in Omni), or its own 24 h bound. Then it sends `stop_session`, stops the
  host and this run's claude, and writes `chat/closed.json` with a reason code. A close
  mid-reply bundles nothing, so only the last finished reply is ever pushed.
- **`summary.json`.** The task message asks the worker to write `<run folder>/summary.json`
  (`done`, `you`) with each update. The wrapper reads it (8 KiB, `O_NOFOLLOW`), keeps only
  those two strings, embeds them in that update (`update_summary` in `result.json` for the
  first), and deletes it, so each update needs its own.
- **Sandbox target.** `_wait_for_result` takes a `result.json` that opens the chat while the
  launcher is still alive as the attempt's result (`chat_open`). The attempt is
  `result_ready` but its `ended_at` stays unset until the chat closes, so `RunView.sandbox`
  reads running and the Omni link reads live.
- **`codaf.run_chats`** (migration 193, `ON DELETE CASCADE` from `runs`). One row per chat: its
  Sandbox, attempt, launcher pid, worker branch, what the run published with (repo, default
  branch, title, ticket and allowed paths: never re-read from the factory, which may change or
  stop validating), `closes_at` (attempt start + 24 h − 10 min), the newest update handled (by
  its bundle's sha256: the `seq` is agent-written, and a forged huge one must not freeze the
  rest), the push state, follow-up PRs, the held reason, `final_push_pending`, and why it
  closed. It stores no token.
- **`ChatKeeper`** (`worker/chats.py`). Each tick starts one background task per due chat (a
  poll every 15 s, or its close), so a slow push never holds up dispatch or the heartbeat.
  Everything it needs is in the row, so a new leader re-attaches on its first tick with no
  extra code. The dispatcher must expose `client`, `run_folder_reader` and
  `owner_workspace_user`. In tests, pass the `SandboxDispatcher` itself as `target_resolver`,
  not a bound method, and `await worker._chats.settle()` after a tick.

## Pushes (`GitHubPublisher.push_update`)
- Each update's bundle goes through the same `BundleChecker` as the first publish.
- **The tree.** It is built on `tree_base_sha`: the run's base, so the diff is the full
  base→head, or for a follow-up PR the default branch's head, so the diff is only what changed
  since the merged worker head. `BundleChecker(since=…)` returns `changes_since[sha]` for each
  asked commit that is base or in `base..head` (never a commit the bundle does not reach).
  `FileChange.old_sha` comes from `diff-tree`; it is full 40-hex output.
- **The parent** is the PR branch's head where the app left it (`pushed_head`), so the
  `force: false` PATCH is a fast-forward. If GitHub moved the branch, the push goes ahead only
  when that commit is in the worker's history (`checked.commits`: the worker "pulled it in"),
  or is this run's own push the app has no record of (its message carries `CoDAF-Run: <run>`:
  the push landed, then opening the PR or recording it failed; without this, every later push
  read "changed" for good). Otherwise it is held with "The PR changed on GitHub. Ask the
  worker to pull it in." A 422 "not a fast forward" race reads the same.
- **Merged → follow-up.** The follow-up comes from `codaf/<n>-<run>-<k+1>`, built on the
  default branch's new head. On that push and every later one, each changed path's blob at
  that head must equal its blob at the merged worker head (contents API). Otherwise the
  follow-up PR would undo someone else's change, so it is held. This uses at most 100 paths.
- **Closed unmerged** stops pushes for good (`pushes_stopped`).
- **GitHub disconnected** holds the push, and `seq` does not advance, so it goes once GitHub
  reconnects. Every other hold or rejection advances `seq`, and the next update tries again.
- **"No changes" first.** The first push with changes opens the PR. The run then goes
  `needs_human` → `in_review` with `ended_at` = then (the day it shipped).
- **Matters** (`publisher/matters.py`) come from that update's own changes (since the last
  pushed worker head): dependency manifests and lockfiles, migrations (added vs changed), CI
  files outside `.github/` (which is denied anyway), deletions, and guardrail blocks since the
  last update (the hook logs' `hook_denials_total + judge_blocked_total`). No model call.
- Every update to the PR, the first publish included (headless runs too), is a `pr_updated`
  event (`{pr, update}`). `RunView.updates` lists the newest 20, newest first.

## Closing
- **Asking.** Close, archive, and a reusable Sandbox's Stop or Delete write `state = closing`
  and `close_reason` (`chats.request_close`). The worker does the rest in a task, so the route
  answers `closing` at once.
- **Mid-reply.** `worker_busy` comes from the wrapper's `chat/status.json`, which is
  agent-writable and only a hint. While it is true, Close answers 409 until `stop_turn: true`.
- **The task** uploads `close.json` and waits for the launcher to exit (≤ 60 s). The wrapper,
  if idle, writes the last finished reply's update first. The task reads `update.json` until
  it shows `closed.json`'s `seq` (the run folder lags a poll), makes the final push, then
  deletes the run's own Sandbox, or runs `reused_reset_argv("end")` in a running reused one.
  Last, one statement sets `closed` and inserts `chat_closed`. The stream ends as soon as the
  chat reads closed, so the row must already be there; that is why it is one statement.
- **A final push that cannot go** (GitHub disconnected, which every redeploy does, or signed
  out) does not hold the close up and is not dropped: the chat closes with
  `final_push_pending`, and the keeper pushes it from the run folder (workspace files outlive
  the Sandbox) once it can. The review caught the first version silently dropping it.
- **Closing by itself.** `closes_at` passed: the 24 h cap. The Sandbox stopped or is gone. The
  launcher died: the wrapper's `closed.json` code maps only to fixed app texts. If the app was
  signed out meanwhile, the reason says the sign-in ran out.
- A restart mid-close leaves `closing`, and the next leader finishes it. `stop()` cancels
  closes and leaves open chats, and the reaper skips every Sandbox with an open or closing chat.

## Elsewhere
- **Gate.** Open chats hold no concurrency slot: their runs are `in_review` or `needs_human`.
  `_todays_run_spend` counts a run whose chat is open, or closed today, whatever day it started.
  A new run whose paths overlap an open chat's ticket starts anyway, with a `gate_warning`
  event in its feed.
- **Reusable Sandbox.** Since #315 a new run joins a box with open chats while it is available
  (`shared-sandbox-315.md`); before, it was skipped. It never waits for the chat, and is never
  reset into the chat's processes. `active_runs` counts busy runs plus open chats, and
  `capacity` is 4.
- **Run stream.** `tail_run_events` stays open while the chat is open or closing. The floor
  stream sends `pr_updated` and `chat_closed` rows as their own frames; one whose data does not
  fit is sent as a `run_event`.
- **Retry.** Retry answers 409 "Close the run's chat first." (and `can_retry` is false) while
  the chat is open: its worker is still on the run's branch.
- **Sign-in.** An open chat in the sign-in's last hour (or signed out) is `needs_you: sign_in`.
  While signed out, `push_held_reason` reads "Sign in again to keep this chat open".

## Limits to know (accepted, or left for later)
- **Forged results and updates.** The run folder is agent-writable, and the owner's Sandbox
  token can write every run's folder. A worker can forge its own first `result.json` with
  `"chat": "open"` while the wrapper lives (it could already kill the wrapper and write one),
  and a worker in another Sandbox could plant an update in this run's folder for up to 24 h.
  Each still goes through this run's bundle check and ticket paths, and shows in its PR diff.
  Narrowing the token (#238) is the real fix.
- **A small restart window.** If the app dies between the first publish and the chat's row,
  the wrapper keeps chatting with no record. A run Sandbox is reaped. A reusable one keeps it
  until the next run's reset.
- **Spend counting.** It counts an open chat's whole `usd_spent` on each day it is open.
- **The Sandbox's idle timeout** stays the wall clock + 10 min. The chat relies on the app's
  15 s exec polls counting as activity, which is worth confirming in the #311 spike.
- Sandbox worker spend is not measured yet (`usd_spent` comes only from in-app LLM calls), so
  "chat spend counts" is the structure, not a number.
- **The merge-commit trap.** "Update branch" on GitHub makes a merge commit, and
  `BundleChecker` refuses merge commits. A worker that pulls that in has to rebase.
- A reused box's real 24 h start is unknown, so its chat may close as "Sandbox stopped" rather
  than at `closes_at`.
- `push_update`'s follow-up check reads each changed path's blob at the default branch's head.
  More than 100 changed paths holds the follow-up.
