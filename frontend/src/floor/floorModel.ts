import type { ApprovalView, RunsView, RunView } from "../api/types";

/**
 * The Floor's sections (spec §2.3) from the contract's views: Needs you (pending approvals and
 * stopped runs), Working, Shipped (the history) and Stopped. Pure.
 */
export interface WaitingItem {
  key: string;
  bay: string | null;
  repo: string | null;
  /** The card's question, in the product's words (§2.8). */
  title: string;
  /** One line of detail; agent-written when `agentText`, a command when `code`. */
  detail: string | null;
  agentText: boolean;
  code: boolean;
  at: string | null;
}

export interface FloorModel {
  waiting: WaitingItem[];
  working: RunView[];
  shipped: RunView[];
  stopped: RunView[];
  queued: number;
  shippedTotal: number;
}

export const WORKING_STATES: ReadonlySet<string> = new Set([
  "queued",
  "dispatched",
  "running",
  "publishing",
  "awaiting_input",
  "needs_human",
  "paused_auth",
]);

/** Two or more digits, mono (spec §2.3). */
export const bayNumber = (seq: number | null | undefined) =>
  seq === null || seq === undefined ? null : String(seq).padStart(2, "0");

function approvalItem(a: ApprovalView): WaitingItem | null {
  const at = { key: a.approval_id, bay: bayNumber(a.seq), repo: a.repo, at: a.created_at, code: false };
  switch (a.kind) {
    case "run_proposal": {
      const [first, ...rest] = a.proposal?.runs ?? [];
      const detail = first ? `${first.repo}: ${first.intent}${rest.length ? ` and ${rest.length} more` : ""}` : null;
      return { ...at, title: "Approve this run?", detail, agentText: true };
    }
    case "command":
      return { ...at, title: "Allow this command?", detail: a.command ? `$ ${a.command.command}` : null, agentText: true, code: true };
    case "tool_write":
      return { ...at, title: "Allow this change?", detail: a.tool_write?.tool_name ?? null, agentText: true };
    case "question":
      return { ...at, title: "The agent asks:", detail: a.question?.text ?? null, agentText: true };
    case "flagged_content": {
      const flag = a.flag;
      const detail = flag ? `${flag.blocked ? "Blocked" : "Flagged"}${flag.source ? ` from ${flag.source}` : ""}` : null;
      return { ...at, title: "Review flagged content", detail, agentText: false };
    }
    default:
      // A kind newer than this build: S4's card list decides how to show it
      return null;
  }
}

function stoppedItem(r: RunView): WaitingItem {
  return {
    key: `stopped:${r.run_id}`,
    bay: bayNumber(r.seq),
    repo: r.repo,
    title: "Run stopped",
    detail: r.outcome.summary ?? r.outcome.reason,
    agentText: true,
    code: false,
    at: r.ended_at ?? r.last_event_at,
  };
}

export function floorModel(runs: RunsView | null, approvals: readonly ApprovalView[]): FloorModel {
  const all = runs?.runs ?? [];
  const stoppedAsks = all.filter((r) => r.needs_you?.reason === "stopped");
  const asked = new Set(stoppedAsks.map((r) => r.run_id));
  return {
    waiting: [
      ...approvals
        .filter((a) => a.status === "pending")
        .map(approvalItem)
        .filter((w): w is WaitingItem => w !== null),
      ...stoppedAsks.map(stoppedItem),
    ],
    working: all.filter((r) => r.pr === null && WORKING_STATES.has(r.state) && !asked.has(r.run_id)),
    shipped: all.filter((r) => r.pr !== null),
    stopped: all.filter((r) => r.pr === null && !WORKING_STATES.has(r.state) && !asked.has(r.run_id)),
    queued: all.filter((r) => r.state === "queued").length,
    shippedTotal: runs?.shipped_total ?? 0,
  };
}
