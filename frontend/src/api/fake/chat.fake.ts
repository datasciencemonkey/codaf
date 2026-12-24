import type { ChatView, PullRequestLink, UpdateSummary, WorkerMessageView } from "../types";
import type { FakeRun, World } from "./scenarios.fake";
import { VIA_APP } from "./via.fake";

/**
 * Open worker chats, Message the worker and the update summaries (#312, design
 * `2026-12-22-open-chat-shared-sandbox-design.md`), ahead of the backend: today's backend sends
 * `chat: null` and answers both routes 409. The fake answers them as the contract describes:
 * - `POST /api/runs/{id}/close`: 409 while the worker is mid-reply unless `stop_turn`; else the
 *   chat is `closing`, and closed a few seconds later ("You closed the chat."), its Omni session
 *   ended and its Sandbox deleted; the run stream then sends `chat_closed`, then `run_end`.
 * - `POST /api/runs/{id}/messages`: `sent`, then `delivered` when the worker takes it; the worker
 *   replies, and when it changed files the app pushes: a new update summary and `pr_updated`.
 * A run without a `world.chats` entry has `chat: null` and `updates: null`, as live.
 */

export interface FakeChat {
  state: ChatView["state"];
  opened_at: number;
  /** The worker is mid-reply (`ChatView.worker_busy`); null: not known. */
  busy: boolean | null;
  /** Why a message can't be sent now; null: it can. */
  blocked: string | null;
  /** Why Close can't be pressed now; null: it can (an open chat only). */
  closeBlocked?: string | null;
  /** Every message the owner sent, oldest first; the newest is `latest_message`. */
  messages: WorkerMessageView[];
  reply: { text: string; at: number } | null;
  last_push_at: number | null;
  held: string | null;
  follow_ups: PullRequestLink[];
  closed_reason: string | null;
  /** Newest first, as `RunView.updates`. */
  updates: UpdateSummary[];
  /** What the worker does next, at these fake times (ms since the scenario started). */
  plan: ChatStep[];
  /** The chat's frames so far, oldest first, as `codaf.events` rows a new stream replays. */
  frames: { event: string; data: string; id: string }[];
}

type ChatStep =
  | { at: number; kind: "deliver"; messageId: string }
  | { at: number; kind: "reply"; text: string; update: Omit<UpdateSummary, "at"> | null }
  | { at: number; kind: "closed"; reason: string };

/** Sends a frame to the run's open streams: `pr_updated`, `chat_closed`, `worker_message`, `worker_reply`, `run_end`. */
export type ChatSend = (run: FakeRun, event: string, data: string, id: string) => void;
type ChatEmit = (run: FakeRun, event: string, data: unknown) => void;

/** Every chat frame is kept for a stream opened later; `run_end` is the stream's, not a row. */
function emitter(world: World, send: ChatSend): ChatEmit {
  return (run, event, data) => {
    const payload = JSON.stringify(data);
    const id = event === "run_end" ? "" : `c:${(world.seq += 1)}`;
    if (event !== "run_end") chatOf(world, run)?.frames.push({ event, data: payload, id });
    send(run, event, payload, id);
  };
}

/** The chat frames a run stream opened now replays, after the run's own events. */
export function chatBacklog(world: World, run: { run_id: string }): FakeChat["frames"] {
  return chatOf(world, run)?.frames ?? [];
}

const iso = (ms: number) => new Date(ms).toISOString();
const SEC = 1000;
/** As the backend clips it (`WorkerReplyView.text`). */
const REPLY_CHARS = 240;
/** A Sandbox's 24 h per-start cap: the latest an open chat can last. */
const DAY = 24 * 3_600_000;

export const chatOf = (world: World, run: { run_id: string }): FakeChat | undefined => world.chats?.[run.run_id];

/** The chat keeps the worker and its Sandbox up past the run's end. */
export function chatLive(world: World, run: { run_id: string }): boolean {
  const s = chatOf(world, run)?.state;
  return s === "open" || s === "closing";
}

/** `RunView.chat`. */
export function chatView(world: World, run: FakeRun): ChatView | null {
  const c = chatOf(world, run);
  if (!c) return null;
  const open = c.state === "open";
  const live = c.state === "open" || (c.state === "none" && (run.state === "running" || run.state === "dispatched" || run.state === "publishing"));
  return {
    state: c.state,
    opened_at: c.state === "none" ? null : iso(c.opened_at),
    closes_at: open ? iso(c.opened_at + DAY) : null,
    closed_reason: c.state === "closed" ? c.closed_reason : null,
    can_close: open && !c.closeBlocked,
    close_blocked_reason: open ? (c.closeBlocked ?? null) : null,
    worker_busy: c.state === "closed" ? null : c.busy,
    can_message: live && c.blocked === null,
    message_blocked_reason: !live ? (c.state === "closing" ? "The chat is closing." : c.state === "closed" ? "The chat is closed." : null) : c.blocked,
    latest_message: c.messages.at(-1) ?? null,
    latest_reply: c.reply ? { run_id: run.run_id, text: c.reply.text.slice(0, REPLY_CHARS), at: iso(c.reply.at) } : null,
    last_push_at: c.last_push_at === null ? null : iso(c.last_push_at),
    push_held_reason: c.held,
    follow_up_prs: c.follow_ups,
  } satisfies ChatView;
}

/** `RunView.updates`: null without a chat record, as live until the backend reports them. */
export function updatesOf(world: World, run: FakeRun): UpdateSummary[] | null {
  return chatOf(world, run)?.updates ?? null;
}

type Body = Record<string, unknown>;
interface Answer {
  status: number;
  body?: unknown;
}
type ChatRoute = [method: string, pattern: RegExp, handle: (m: RegExpMatchArray, body: Body) => Answer];

const refuse = (status: number, detail: string): Answer => ({ status, body: { detail } });

export function chatRoutes(world: World, send: ChatSend): ChatRoute[] {
  const emit = emitter(world, send);
  const find = (id: string) => world.runs.find((r) => r.run_id === decodeURIComponent(id));
  const elapsed = () => world.now - world.start;
  return [
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/close$/,
      (m, body) => {
        const run = find(m[1]);
        if (!run) return refuse(404, "Run not found");
        const c = chatOf(world, run);
        if (!c || c.state !== "open") return refuse(409, "This run has no open chat.");
        if (c.closeBlocked) return refuse(409, c.closeBlocked);
        if (c.busy && body.stop_turn !== true) return refuse(409, "The worker is mid-reply. Close again to stop that reply and close the chat.");
        c.state = "closing";
        c.busy = false;
        // The reply it was writing stops, and with it whatever it would have pushed
        c.plan = [{ at: elapsed() + 3 * SEC, kind: "closed", reason: "You closed the chat." }];
        return { status: 200, body: { run_id: run.run_id, chat: chatView(world, run) } };
      },
    ],
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/messages$/,
      (m, body) => {
        const run = find(m[1]);
        if (!run) return refuse(404, "Run not found");
        const text = body.text;
        // As the route's validation: 1 to 8000 characters, at least one not whitespace
        if (typeof text !== "string" || text.length < 1 || text.length > 8000 || !/\S/.test(text)) {
          return { status: 422, body: { detail: [{ loc: ["body", "text"], msg: "invalid", type: "value_error" }] } };
        }
        const c = chatOf(world, run);
        const view = c && chatView(world, run);
        if (!c || !view?.can_message) return refuse(409, view?.message_blocked_reason ?? "Messages to the worker aren't available yet.");
        const message: WorkerMessageView = {
          message_id: `msg_${(world.seq += 1)}`,
          run_id: run.run_id,
          text,
          sent_at: iso(world.now),
          state: "sent",
          reason: null,
          // The app's own route (#346): an MCP client's message comes in through /mcp
          ...VIA_APP,
        };
        c.messages.push(message);
        emit(run, "worker_message", message);
        // Busy, it waits for the reply in hand; idle, the worker takes it at once
        const start = elapsed() + (c.busy ? 6 : 2) * SEC;
        c.plan.push(
          { at: start, kind: "deliver", messageId: message.message_id },
          {
            at: start + 8 * SEC,
            kind: "reply",
            text: "Done. I changed 1 file and the tests pass.",
            update: run.pr_url ? { done: "Did what you asked. 1 file changed, tests pass.", you: null, matters: [] } : null,
          }
        );
        return { status: 200, body: message };
      },
    ],
  ];
}

/** Move every chat's plan to `world.now`: deliveries, replies (with their push) and closes. */
export function stepChats(world: World, send: ChatSend) {
  const emit = emitter(world, send);
  const elapsed = world.now - world.start;
  for (const run of world.runs) {
    const c = chatOf(world, run);
    if (!c) continue;
    while (c.plan.length > 0 && c.plan[0].at <= elapsed) {
      const step = c.plan.shift()!;
      if (step.kind === "deliver") {
        const message = c.messages.find((x) => x.message_id === step.messageId);
        if (!message) continue;
        message.state = "delivered";
        c.busy = true;
        emit(run, "worker_message", message);
      } else if (step.kind === "reply") {
        c.busy = false;
        c.reply = { text: step.text, at: world.now };
        emit(run, "worker_reply", { run_id: run.run_id, text: step.text.slice(0, REPLY_CHARS), at: iso(world.now) });
        if (step.update && run.pr_url && c.held === null) {
          const update = { ...step.update, at: iso(world.now) };
          c.updates = [update, ...c.updates];
          c.last_push_at = world.now;
          const number = Number(run.pr_url.match(/\/pull\/(\d+)/)?.[1] ?? 0);
          const pr = c.follow_ups.at(-1) ?? { url: run.pr_url, number, state: run.pr_state ?? null };
          emit(run, "pr_updated", { run_id: run.run_id, at: iso(world.now), pr, update });
        }
      } else {
        c.state = "closed";
        c.closed_reason = step.reason;
        c.busy = null;
        if (run.omni_session) run.omni_session = { ...run.omni_session, state: "ended", ended_at: iso(world.now) };
        emit(run, "chat_closed", { run_id: run.run_id, at: iso(world.now), reason: step.reason });
        emit(run, "run_end", { run_id: run.run_id, state: run.state });
      }
    }
  }
}

/** A chat record for a seeded run; `ago` is ms before `now`. */
export function seedChat(now: number, over: Partial<FakeChat> & { openedAgo?: number } = {}): FakeChat {
  const { openedAgo = 30 * 60 * SEC, ...rest } = over;
  return {
    state: "open",
    opened_at: now - openedAgo,
    busy: false,
    blocked: null,
    messages: [],
    reply: null,
    last_push_at: null,
    held: null,
    follow_ups: [],
    closed_reason: null,
    updates: [],
    plan: [],
    frames: [],
    ...rest,
  };
}

/**
 * The frames a seeded chat's history left on its run stream: a `pr_updated` for each update the
 * chat pushed (all but the first, which was the run's own publish), and its `chat_closed`.
 */
export function withHistory(run: FakeRun, chat: FakeChat): FakeChat {
  const number = Number(run.pr_url?.match(/\/pull\/(\d+)/)?.[1] ?? 0);
  const pr: PullRequestLink | null = run.pr_url ? { url: run.pr_url, number, state: run.pr_state ?? null } : null;
  const pushes = pr ? chat.updates.slice(0, -1).reverse() : [];
  const frames = pushes.map((update, i) => ({
    event: "pr_updated",
    data: JSON.stringify({ run_id: run.run_id, at: update.at, pr: chat.follow_ups.at(-1) ?? pr, update }),
    id: `c:seed${i}`,
  }));
  if (chat.state === "closed" && chat.closed_reason) {
    const at = run.omni_session?.ended_at ?? iso(chat.opened_at);
    frames.push({ event: "chat_closed", data: JSON.stringify({ run_id: run.run_id, at, reason: chat.closed_reason }), id: "c:seedclosed" });
  }
  return { ...chat, frames };
}
