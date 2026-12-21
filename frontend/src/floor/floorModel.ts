import type { ApprovalView, RunsView, RunView } from "../api/types";
import { KNOWN_KINDS } from "./approvalText";

/**
 * The Floor's sections (spec §2.3) from the contract's views: Needs you (pending approvals and
 * stopped runs), Working, Shipped (the history) and Stopped. Pure.
 */
export interface FloorModel {
  /** The keys of everything that needs the owner: pending approvals, then stopped runs. */
  waiting: string[];
  /** Runs that stopped and ask to be tried again (Needs you, §2.8). */
  stoppedAsks: RunView[];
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

export function floorModel(runs: RunsView | null, approvals: readonly ApprovalView[]): FloorModel {
  const all = runs?.runs ?? [];
  const stoppedAsks = all.filter((r) => r.needs_you?.reason === "stopped");
  const asked = new Set(stoppedAsks.map((r) => r.run_id));
  return {
    waiting: [
      // A kind newer than this build has no card, so it is not counted either
      ...approvals.filter((a) => a.status === "pending" && KNOWN_KINDS.has(a.kind)).map((a) => a.approval_id),
      ...stoppedAsks.map((r) => `stopped:${r.run_id}`),
    ],
    stoppedAsks,
    working: all.filter((r) => r.pr === null && WORKING_STATES.has(r.state) && !asked.has(r.run_id)),
    shipped: all.filter((r) => r.pr !== null),
    stopped: all.filter((r) => r.pr === null && !WORKING_STATES.has(r.state) && !asked.has(r.run_id)),
    queued: all.filter((r) => r.state === "queued").length,
    shippedTotal: runs?.shipped_total ?? 0,
  };
}
