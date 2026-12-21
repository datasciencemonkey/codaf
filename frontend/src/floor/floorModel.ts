import type { ApprovalView, RunsView, RunView } from "../api/types";
import { KNOWN_KINDS } from "./approvalText";
import type { RepoCounts } from "./runsModel";

/**
 * The Floor's sections (spec §2.3) from the contract's views: Needs you (pending approvals and
 * stopped runs), Working, Shipped (the history) and Stopped. Pure.
 */
export interface FloorModel {
  /** The keys of everything that needs the owner: pending approvals, then stopped runs. */
  waiting: string[];
  /** The pending approvals Needs you draws a card for. */
  cards: ApprovalView[];
  /** Runs that stopped and ask to be tried again (Needs you, §2.8). */
  stoppedAsks: RunView[];
  working: RunView[];
  shipped: RunView[];
  stopped: RunView[];
  queued: number;
  shippedTotal: number;
  /** Every repo the runs span, in the server's order, with the counts above. */
  repos: RepoCounts[];
}

/**
 * As `RunView`'s section rule: needs_human is not one. Its latest attempt asks to be tried again
 * (`needs_you` "stopped", Needs you); once it was, it stays needs_human as history (#260).
 */
export const WORKING_STATES: ReadonlySet<string> = new Set([
  "queued",
  "dispatched",
  "running",
  "publishing",
  "awaiting_input",
  "paused_auth",
]);

/** Two or more digits, mono (spec §2.3). */
export const bayNumber = (seq: number | null | undefined) =>
  seq === null || seq === undefined ? null : String(seq).padStart(2, "0");

export function floorModel(runs: RunsView | null, approvals: readonly ApprovalView[]): FloorModel {
  const all = runs?.runs ?? [];
  const stoppedAsks = all.filter((r) => r.needs_you?.reason === "stopped");
  const asked = new Set(stoppedAsks.map((r) => r.run_id));
  // A kind newer than this build has no card, so it is not counted either
  const cards = approvals.filter((a) => a.status === "pending" && KNOWN_KINDS.has(a.kind));
  const working = all.filter((r) => r.pr === null && WORKING_STATES.has(r.state) && !asked.has(r.run_id));
  const inRepo = (repo: string) => (x: { repo: string | null }) => x.repo === repo;
  return {
    waiting: [...cards.map((a) => a.approval_id), ...stoppedAsks.map((r) => `stopped:${r.run_id}`)],
    cards,
    stoppedAsks,
    working,
    shipped: all.filter((r) => r.pr !== null),
    stopped: all.filter((r) => r.pr === null && !WORKING_STATES.has(r.state) && !asked.has(r.run_id)),
    queued: all.filter((r) => r.state === "queued").length,
    shippedTotal: runs?.shipped_total ?? 0,
    repos: (runs?.repos ?? []).map((r) => {
      const bays = working.filter(inRepo(r.repo)).length;
      const stopped = stoppedAsks.filter(inRepo(r.repo)).length;
      return { ...r, needs_you: cards.filter(inRepo(r.repo)).length + stopped, working: bays, unfinished: bays + stopped };
    }),
  };
}
