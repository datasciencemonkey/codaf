import type { RunView } from "../api/types";
import { AGENT_LABEL, guardrailWords, STATIONS, trackOf } from "../floor/runsModel";

/**
 * One run as the Cell draws it (Floorplan spec §4.3, #227). The Cell is the run's Sandbox seen
 * end-on: the core is the Sandbox, five rings are the guardrail layers, the outer band is where
 * results land. The run's line leaves the core in its agent's colour and reaches as far as the
 * run has got. Pure: both renderers draw this model, the S1 SVG `CellGlyph` and the live WebGL
 * scene (`cellScene.ts`), so a fact is mapped onto a mark here once.
 *
 * It is not the Home detector's `EventModel`: the Cell has one run and no lettered branches.
 * Its guardrail marks sit on the run's own line where it crosses a ring (S1's picture).
 */

export type CellRun = Pick<
  RunView,
  | "seq"
  | "agent"
  | "state"
  | "stage"
  | "event_count"
  | "guardrails"
  | "needs_you"
  | "pr"
  | "queue_position"
  | "last_event_at"
  | "attempt"
>;

export interface CellModel {
  agent: RunView["agent"];
  /** Where the line leaves the core, in degrees (0° right, negative upward, as in SVG). */
  heading: number;
  /** The line's signed curvature radius, in view-box units. */
  rho: number;
  /**
   * How far the line reaches: 0 the core (queued), 1 ring 1 (a Sandbox), 2 to 4 while working
   * (advancing with events on a bounded scale), 5 ring 5 (publishing), 6 the outer band (shipped).
   */
  progress: number;
  /** The Sandbox exists: the core is drawn solid, not as a dashed outline. */
  started: boolean;
  /** Waiting for the owner (`needs_you`): the line is dashed. */
  waiting: boolean;
  /** Which guardrails fired: a bar on ring 2, a bar on ring 3, an outline beside ring 3. */
  guards: { hook: boolean; judgeBlocked: boolean; judgeFlagged: boolean };
  /** A solid block on the band for a pull request, an amber one for a stop. */
  block: "landed" | "stopped" | null;
  /** The run will not move again: the live Cell draws one frame and no camera motion. */
  finished: boolean;
  /** The same facts in words: the Cell's accessible name. */
  description: string;
}

/** Events that carry a working run from ring 2 to ring 4; past this the line stays at ring 4. */
export const WORKING_EVENTS = 40;
/** The golden angle: consecutive bays leave the core well apart. */
const GOLDEN = 137.508;
const CURVE = 64;
const FINISHED = new Set<RunView["state"]>(["in_review", "done", "failed", "cancelled", "closed_unmerged"]);

function progressOf(run: CellRun): number {
  switch (run.stage) {
    case "queued":
      return 0;
    case "sandbox":
      return 1;
    case "working":
      return 2 + 2 * Math.min(1, run.event_count / WORKING_EVENTS);
    case "publishing":
      return 5;
    default:
      return 6;
  }
}

function describe(run: CellRun): string {
  const station = STATIONS[trackOf(run, 0).reached];
  const where = run.state === "failed" ? `stopped at ${station}` : `at ${station}`;
  const guards = guardrailWords(run.guardrails);
  return [
    `${AGENT_LABEL[run.agent]} run ${where}.`,
    ...(guards.length ? [`${guards.join(" · ")}.`] : []),
    ...(run.needs_you ? [run.needs_you.reason === "connect_github" ? "Waiting for GitHub." : "Waiting for you."] : []),
    ...(run.pr ? [`Pull request #${run.pr.number} landed.`] : []),
  ].join(" ");
}

export function runToCellModel(run: CellRun): CellModel {
  const g = run.guardrails;
  return {
    agent: run.agent,
    heading: ((run.seq * GOLDEN) % 360) - 90,
    rho: (run.seq % 2 ? 1 : -1) * CURVE,
    progress: progressOf(run),
    started: run.stage !== "queued",
    waiting: run.needs_you !== null,
    guards: { hook: g.hook_denials_total > 0, judgeBlocked: g.judge_blocked_total > 0, judgeFlagged: g.judge_flagged_total > 0 },
    block: run.pr ? "landed" : run.state === "failed" ? "stopped" : null,
    finished: FINISHED.has(run.state),
    description: describe(run),
  };
}
