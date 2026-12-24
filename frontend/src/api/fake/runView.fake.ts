import type { ChatView, RepoSummary, RunView } from "../types";

/**
 * One `RunView` for unit tests (Floorplan S1, #209): a Claude run working in acme/connector,
 * with every field the contract requires. Override what the test is about.
 */
export const FAKE_NOW = Date.parse("2026-12-21T14:00:00Z");

const ago = (ms: number) => new Date(FAKE_NOW - ms).toISOString();

export function fakeRunView(over: Partial<RunView> = {}): RunView {
  return {
    run_id: "run_08",
    seq: 8,
    repo: "acme/connector",
    repo_url: "https://github.com/acme/connector",
    intent: "check the User-Agent",
    title: null,
    track: "connected_isv",
    agent: "claude",
    state: "running",
    stage: "working",
    queue_position: null,
    attempt: 1,
    created_at: ago(5 * 60_000),
    started_at: ago(4 * 60_000),
    ended_at: null,
    last_event_at: ago(4_000),
    event_count: 3,
    sandbox: { name: "pf-run-08", state: "running", url: null, deleted_at: null, reusable: false },
    omni_session: null,
    trace_url: null,
    pr: null,
    needs_you: null,
    held_reason: null,
    outcome: { summary: null, reason: null },
    guardrails: {
      hook_denials_total: 0,
      judge_blocked_total: 0,
      judge_flagged_total: 0,
      hook_denials: [],
      judge_flags: [],
    },
    evidence: null,
    can_cancel: true,
    can_retry: false,
    archived_at: null,
    can_archive: false,
    chain_run_ids: [over.run_id ?? "run_08"],
    parent_run_id: null,
    waiting_for_sandbox: null,
    // #312: null until the backend opens chats and writes update summaries
    chat: null,
    updates: null,
    // #348: null while the app's run terminal is off
    terminal: null,
    ...over,
  } satisfies RunView;
}

export function fakeRepoSummary(over: Partial<RepoSummary> = {}): RepoSummary {
  return {
    repo: "acme/connector",
    repo_url: "https://github.com/acme/connector",
    needs_you: 0,
    working: 1,
    shipped: 0,
    last_event_at: ago(4_000),
    ...over,
  } satisfies RepoSummary;
}

/** An open worker chat (#312) on a run that shipped, its worker idle and reachable. */
export function fakeChatView(over: Partial<ChatView> = {}): ChatView {
  return {
    state: "open",
    opened_at: ago(30 * 60_000),
    closes_at: new Date(FAKE_NOW + 23 * 3_600_000).toISOString(),
    closed_reason: null,
    can_close: true,
    close_blocked_reason: null,
    worker_busy: false,
    can_message: true,
    message_blocked_reason: null,
    latest_message: null,
    latest_reply: null,
    last_push_at: null,
    push_held_reason: null,
    follow_up_prs: [],
    ...over,
  } satisfies ChatView;
}
