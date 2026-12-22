import type { RunView, UpdateSummary, WorkerMessageView, WorkerReplyView } from "../api/types";
import { allowedHref } from "./approvalText";

/**
 * A run's worker chat as pure data (#312; #316, #317, #319). Every word and link here comes from
 * the run's own view (`RunView.chat`, `omni_session`, `pr`); a null field is absent, never
 * filled in. The design: `docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md`.
 */

type ChatRun = Pick<RunView, "state" | "pr" | "chat"> & Partial<Pick<RunView, "omni_session">>;

/** Open or closing: the worker is still up after the run's first task, until Close. */
export function chatLive(run: Partial<Pick<RunView, "chat">>): boolean {
  return run.chat?.state === "open" || run.chat?.state === "closing";
}

/** "Shipped · chat open", "No changes · chat open", "… · closing the chat"; null when no chat is up. */
export function chatWord(run: ChatRun): string | null {
  if (!chatLive(run)) return null;
  const left = run.pr ? "Shipped" : "No changes";
  return `${left} · ${run.chat?.state === "closing" ? "closing the chat" : "chat open"}`;
}

/**
 * Where the chat is in Omni: the live session while it is open ("Chat in Omni"), the read-only
 * transcript once it closed ("Open in Omni"). Only a real https URL on an allowed host.
 */
export function chatLink(run: ChatRun, allowedHosts: readonly string[]): { label: string; href: string } | null {
  const session = run.omni_session;
  if (!run.chat || !session?.url) return null;
  if (chatLive(run)) {
    const href = session.state === "live" ? allowedHref(session.url, allowedHosts) : null;
    return href ? { label: "Chat in Omni", href } : null;
  }
  if (run.chat.state !== "closed") return null;
  const href = allowedHref(session.url, allowedHosts);
  return href ? { label: "Open in Omni", href } : null;
}

/** A worker is up in its Sandbox: starting, working or publishing. */
const WORKER_UP: ReadonlySet<string> = new Set(["dispatched", "running", "publishing"]);

/**
 * "Message the worker" (#317): next to the worker on a working run and on an open chat; gone
 * once the chat is closed, and absent while the backend reports no chat. `disabled` is why the
 * worker can't take a message now, in the backend's words.
 */
export function bubbleOf(run: Pick<RunView, "state" | "chat">): { disabled: string | null } | null {
  const chat = run.chat;
  if (!chat) return null;
  const shown = chatLive(run) || (chat.state === "none" && WORKER_UP.has(run.state));
  if (!shown) return null;
  return { disabled: chat.can_message ? null : (chat.message_blocked_reason ?? "The worker can't take messages right now.") };
}

const RANK: Record<WorkerMessageView["state"], number> = { sent: 0, delivered: 1, failed: 1 };

/**
 * The owner's newest message, from the view, the send's own reply and the run stream: the newest
 * one sent, at the furthest state any of them saw it reach (a poll can lag a frame).
 */
export function latestMessage(...seen: (WorkerMessageView | null | undefined)[]): WorkerMessageView | null {
  let best: WorkerMessageView | null = null;
  for (const m of seen) {
    if (!m) continue;
    if (!best) best = m;
    else if (m.message_id === best.message_id) best = RANK[m.state] > RANK[best.state] ? m : best;
    else if (Date.parse(m.sent_at) > Date.parse(best.sent_at)) best = m;
  }
  return best;
}

/** The worker's newest reply, from the view or the run stream. */
export function latestReply(...seen: (WorkerReplyView | null | undefined)[]): WorkerReplyView | null {
  return seen.reduce<WorkerReplyView | null>((best, r) => (r && (!best || Date.parse(r.at) > Date.parse(best.at)) ? r : best), null);
}

/** The PR's updates, newest first: the view's, with any the run stream brought since (#319). */
export function updatesOf(view: readonly UpdateSummary[] | null, live: readonly UpdateSummary[] = []): UpdateSummary[] {
  // By instant, not by text: the view and a frame may write the same time differently
  const known = new Set((view ?? []).map((u) => Date.parse(u.at)));
  const fresh = live.filter((u) => !known.has(Date.parse(u.at)));
  return [...fresh, ...(view ?? [])].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
}
