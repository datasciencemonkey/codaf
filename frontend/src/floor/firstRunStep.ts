import type { ApprovalView, RunsView, RunView } from "../api/types";

/**
 * The first-run tutorial level (Floorplan spec §2.9, S6 #224): five stations, Connect → Ask →
 * Approve → Watch → Collect, plus "Step in" between Watch and Collect only when an approval for
 * the run really arises. Every station fills only from real state; nothing here is stored except
 * the one fact a reload can't recover (an approval was seen, `steppedIn`). Pure.
 */

export type StationId = "connect" | "ask" | "approve" | "watch" | "step_in" | "collect";

export interface Station {
  id: StationId;
  label: string;
  done: boolean;
}

export interface FirstRunFacts {
  /** The background sign-in is on and GitHub is connected (`ConnectionsView`); null until read. */
  connected: boolean | null;
  /** The owner's turns in the conversation; null until it is read. */
  ownerTurns: number | null;
  /** The conversation has a reply in flight (`ConversationView.in_flight_turn_id`). */
  agentAnswering: boolean;
  /** Every run the runs view lists. */
  runs: readonly RunView[];
  /** What Needs you lists, still pending. */
  pending: readonly ApprovalView[];
  /** An approval for one of the runs was seen pending in this session. */
  steppedIn: boolean;
}

export interface FirstRunStep {
  stations: Station[];
  /** The first station not yet done; null once a run has shipped. */
  current: StationId | null;
  /** The run the tutorial follows: the first to ship, else one still going, else the newest. */
  run: RunView | null;
  /** That run ended without a pull request: it stopped (failed) or was cancelled or closed. */
  ended: "stopped" | "cancelled" | null;
  /** The run proposal waiting in Needs you (the Approve station's card). */
  proposal: ApprovalView | null;
  /** A pending approval for a run (the Step in station's card). */
  ask: ApprovalView | null;
  /** Approve is next and the agent is still writing its reply (no proposal yet). */
  drafting: boolean;
  /** The Next line's words when no earlier rule applies (§2.4 rule 10). */
  line: string;
}

const LABEL: Record<StationId, string> = {
  connect: "Connect",
  ask: "Ask",
  approve: "Approve",
  watch: "Watch",
  step_in: "Step in",
  collect: "Collect",
};

const WORKING_OR_LATER: ReadonlySet<RunView["stage"]> = new Set(["working", "publishing", "shipped"]);
const GOING: ReadonlySet<RunView["state"]> = new Set([
  "queued",
  "dispatched",
  "running",
  "publishing",
  "awaiting_input",
  "needs_human",
  "paused_auth",
]);
/** The asks a run stops and waits on (a flag on its output is reviewed, never waited on). */
const WAITS_ON: ReadonlySet<ApprovalView["kind"]> = new Set(["command", "question"]);

export function firstRunStep(f: FirstRunFacts): FirstRunStep {
  const shipped = f.runs.find((r) => r.pr !== null) ?? null;
  const run = shipped ?? f.runs.find((r) => GOING.has(r.state)) ?? f.runs[0] ?? null;
  const ended = run && !shipped && !GOING.has(run.state) ? (run.state === "failed" ? "stopped" : "cancelled") : null;
  const ids = new Set(f.runs.map((r) => r.run_id));
  const proposal = f.pending.find((a) => a.kind === "run_proposal") ?? null;
  const ask = f.pending.find((a) => WAITS_ON.has(a.kind) && a.run_id !== null && ids.has(a.run_id)) ?? null;
  const stepIn = ask !== null || f.steppedIn;

  const done: [StationId, boolean][] = [
    ["connect", f.connected === true],
    ["ask", (f.ownerTurns ?? 0) > 0 || f.runs.length > 0],
    ["approve", f.runs.length > 0],
    ["watch", f.runs.some((r) => WORKING_OR_LATER.has(r.stage))],
    ...(stepIn ? [["step_in", ask === null || shipped !== null] as [StationId, boolean]] : []),
    ["collect", shipped !== null],
  ];
  const stations = done.map(([id, isDone]) => ({ id, label: LABEL[id], done: isDone }));
  const current = stations.find((s) => !s.done)?.id ?? null;

  const drafting = current === "approve" && proposal === null && f.agentAnswering;
  const line = lineFor(current, drafting, proposal, ended);
  return { stations, current, run, ended, proposal, ask, drafting, line };
}

function lineFor(
  current: StationId | null,
  drafting: boolean,
  proposal: ApprovalView | null,
  ended: FirstRunStep["ended"]
): string {
  // A run that ended is never "starting" or "working", whatever station it reached
  if (current !== null && current !== "connect" && current !== "ask" && ended) {
    return ended === "stopped" ? "Your first run stopped." : "Your first run was cancelled.";
  }
  switch (current) {
    case "connect":
      return "Connect Databricks and GitHub to start.";
    case "ask":
      return "Ask the agent to validate a repo.";
    case "approve":
      if (proposal) return "Approve the run the agent drafted.";
      return drafting ? "The agent is drafting a run." : "Name a repo for the agent to validate.";
    case "watch":
      return "Your first run is starting.";
    case "step_in":
      return "Your first run needs you.";
    case "collect":
      return "Your first run is working.";
    default:
      return "Your first pull request is in Shipped.";
  }
}

/** What this browser remembers (`localStorage`): the tutorial began here, or it is over. */
export type FirstRunMemory = "started" | "done" | null;

/**
 * Whether the tutorial shows (§2.9): on an empty install, and through its own first run after
 * that; never on an install that already had runs, and never again once it ended or was skipped.
 */
export function firstRunGate(
  memory: FirstRunMemory,
  runs: Pick<RunsView, "runs" | "shipped_total"> | null
): "show" | "hide" | "wait" {
  if (memory === "done") return "hide";
  if (!runs) return "wait";
  if (memory === "started") return "show";
  return runs.runs.length === 0 && runs.shipped_total === 0 ? "show" : "hide";
}
