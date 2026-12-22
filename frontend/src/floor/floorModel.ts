import type { ApprovalView, RunsView, RunView } from "../api/types";
import { KNOWN_KINDS } from "./approvalText";
import { chatLive } from "./chatModel";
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
  /**
   * The Working bays that wait on the owner with no card in Needs you (a sign-in, GitHub): the
   * Working header's "N need you" beyond the cards, and needs you on the status chart (#320).
   */
  held: RunView[];
  shipped: RunView[];
  stopped: RunView[];
  /**
   * The attempts each drawn run retried or resumed, newest first, by its run id (#293): an
   * attempt chain is one row, the newest attempt's, and these are drawn inside its open bay.
   */
  earlier: Map<string, RunView[]>;
  queued: number;
  /**
   * Runs under Working whose chat is open and whose worker is not replying (#316): drawn there,
   * but not counted as working anywhere (the Next line, Home, the Working header).
   */
  chatting: number;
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

/**
 * An attempt chain as one row (#293): `parent_run_id` names the attempt a run retried or resumed
 * (#278). A run another run names is superseded: it is not a row of its own under Working or
 * Stopped, and the newest attempt carries it. A parent that is not in the view is not drawn.
 */
function attemptChains(all: readonly RunView[]): { superseded: Set<string>; earlier: Map<string, RunView[]> } {
  const byId = new Map(all.map((r) => [r.run_id, r]));
  const superseded = new Set(
    all.flatMap((r) => (r.parent_run_id && r.parent_run_id !== r.run_id && byId.has(r.parent_run_id) ? [r.parent_run_id] : []))
  );
  const earlier = new Map<string, RunView[]>();
  for (const head of all) {
    if (superseded.has(head.run_id)) continue;
    const chain: RunView[] = [];
    const seen = new Set([head.run_id]);
    for (let p = byId.get(head.parent_run_id ?? ""); p && !seen.has(p.run_id); p = byId.get(p.parent_run_id ?? "")) {
      chain.push(p);
      seen.add(p.run_id);
    }
    if (chain.length) earlier.set(head.run_id, chain);
  }
  return { superseded, earlier };
}

/**
 * What the run needs from the owner, as the Floor counts it. An open chat is never a stopped
 * run (#316): a chat that left no changes reads `needs_human`, so the backend says "stopped",
 * but its worker is up and Try again is refused until it closes. Its sign-in ask still counts.
 */
export function asksOwner(r: RunView): RunView["needs_you"] {
  return r.needs_you?.reason === "stopped" && chatLive(r) ? null : r.needs_you;
}

/** An open chat whose worker waits for the owner's next message: up, but not working. */
export const idleChat = (r: RunView) => chatLive(r) && r.chat?.worker_busy !== true && asksOwner(r) === null;

export function floorModel(runs: RunsView | null, approvals: readonly ApprovalView[]): FloorModel {
  const all = runs?.runs ?? [];
  const { superseded, earlier } = attemptChains(all);
  const stoppedAsks = all.filter((r) => asksOwner(r)?.reason === "stopped");
  const asked = new Set(stoppedAsks.map((r) => r.run_id));
  // A kind newer than this build has no card, so it is not counted either
  const cards = approvals.filter((a) => a.status === "pending" && KNOWN_KINDS.has(a.kind));
  // Its own row: not an ask in Needs you, and not an attempt a newer one carries
  const own = (r: RunView) => r.pr === null && !asked.has(r.run_id) && !superseded.has(r.run_id);
  // A run whose chat is open and left no PR is still up: its worker waits for the owner (#316)
  const up = (r: RunView) => WORKING_STATES.has(r.state) || chatLive(r);
  const working = all.filter((r) => own(r) && up(r));
  const inRepo = (repo: string) => (x: { repo: string | null }) => x.repo === repo;
  const carded = new Set(cards.flatMap((c) => [c.approval_id, ...(c.run_id === null ? [] : [c.run_id])]));
  return {
    waiting: [...cards.map((a) => a.approval_id), ...stoppedAsks.map((r) => `stopped:${r.run_id}`)],
    cards,
    stoppedAsks,
    working,
    held: working.filter((b) => {
      const needs = asksOwner(b);
      return needs !== null && !carded.has(b.run_id) && !needs.approval_ids.some((id) => carded.has(id));
    }),
    shipped: all.filter((r) => r.pr !== null),
    stopped: all.filter((r) => own(r) && !up(r)),
    earlier,
    queued: all.filter((r) => r.state === "queued").length,
    chatting: working.filter(idleChat).length,
    shippedTotal: runs?.shipped_total ?? 0,
    repos: (runs?.repos ?? []).map((r) => {
      const bays = working.filter(inRepo(r.repo));
      // A bay that needs the owner (an approval, a sign-in, GitHub) counts as needs you, not as
      // working, as the server's own summary does (#302); it is still drawn under Working
      const asking = [...bays.filter((b) => asksOwner(b) !== null), ...stoppedAsks.filter(inRepo(r.repo))];
      const asked = new Set(asking.map((b) => b.run_id));
      const theirs = new Set(asking.flatMap((b) => b.needs_you?.approval_ids ?? []));
      // A card is counted once: with its run when that run asks, else on its own (a proposal)
      const loose = cards.filter(inRepo(r.repo)).filter((c) => !theirs.has(c.approval_id) && !(c.run_id !== null && asked.has(c.run_id)));
      return {
        ...r,
        needs_you: asking.length + loose.length,
        working: bays.filter((b) => asksOwner(b) === null && !idleChat(b)).length,
        unfinished: bays.length + stoppedAsks.filter(inRepo(r.repo)).length,
      };
    }),
  };
}
