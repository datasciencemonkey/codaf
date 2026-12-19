/**
 * The workstation's live event (#169, design spec §3, §8.2, §14): `/api/runs` and each run's
 * `results` (#145, #156) turned into the `EventModel` the event display draws, plus the words for
 * its text list and accessible name. Pure: no DOM, no fetch.
 *
 * - One run is one line: green for Claude Code, blue for Codex. The agent is the run's factory
 *   `harness` (the worker picks the agent from it at dispatch; `runs.harness` is never written).
 * - In flight (`queued`, `dispatched`, `running`, `publishing`): a solid line, no block.
 * - `awaiting_input`: dashed.
 * - Landed (`in_review`, `done`): a block on the outer ring.
 * - A problem state (`failed`, `needs_human`, `paused_auth`): an amber block, never red.
 * - Hook denials: one amber stop at ring 2 per run. Judge blocks: one amber stop at ring 3. Judge
 *   flags (0.8 to 0.9, not blocked): one amber outline at ring 3. Counts are in the words.
 * - `cancelled` and `closed_unmerged` runs are not part of the event.
 */
import { parseRunResults } from "../runs/RunResults";
import {
  AGENT_LABEL,
  LAYER_LABEL,
  type Agent,
  type EventFlag,
  type EventModel,
  type EventRun,
  type EventStop,
} from "../home/eventDisplay/model";

/** The fields of an `/api/runs` entry the event reads. */
export interface LiveRunInput {
  run_id: string;
  factory_id: string;
  issue_number?: number;
  state: string;
  results?: unknown;
}

/** The fields of an `/api/factories` entry the event reads. */
export interface LiveFactoryInput {
  factory_id: string;
  config?: { harness?: unknown } | null;
}

export type LiveMarkKind = "hook_denied" | "judge_blocked" | "judge_flagged";

export interface LiveMark {
  key: string;
  kind: LiveMarkKind;
  ring: 2 | 3;
  count: number;
  /** The mark in words, as the text list and the accessible name say it. */
  text: string;
}

export interface LiveEventRow {
  runId: string;
  issueNumber: number | null;
  agent: Agent;
  /** How the run is drawn. */
  mark: EventRun["state"];
  /** The run's state in words. */
  status: string;
  marks: LiveMark[];
}

export interface LiveEvent {
  model: EventModel;
  /** One per drawn run, in the API's order (newest first). */
  rows: LiveEventRow[];
  /** Runs in the event that were left out to keep the drawing readable. */
  omitted: number;
}

/** The detector is small on the workstation: past this many lines it stops being readable. */
export const MAX_LIVE_RUNS = 8;

const STATES: Record<string, [EventRun["state"], string]> = {
  queued: ["running", "Queued"],
  dispatched: ["running", "Starting"],
  running: ["running", "Running"],
  publishing: ["running", "Publishing results"],
  awaiting_input: ["drafted", "Waiting for your answer"],
  in_review: ["landed", "Results landed, pull request open"],
  done: ["landed", "Results landed"],
  failed: ["stopped", "Failed"],
  needs_human: ["stopped", "Needs you"],
  paused_auth: ["stopped", "Paused for sign-in"],
};
const NOT_IN_EVENT = new Set(["cancelled", "closed_unmerged"]);

/**
 * Runs are placed on a lattice of 24° steps from their hashed heading. Each wants 36° of room
 * (a key sits up to 9° beside its run, so two runs' keys stay at least 18° apart); a run that
 * cannot get it takes 24°, which 15 steps always find for 8 runs.
 */
const STEP = 24;
const ROOM = [36, 24] as const;

/** FNV-1a: a run's heading and curvature follow from its id, so it never moves on a refresh. */
function hash(text: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const KEYS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";

function agentOf(factoryId: string, factories: readonly LiveFactoryInput[]): Agent {
  const harness = factories.find((f) => f.factory_id === factoryId)?.config?.harness;
  return harness === "codex" ? "codex" : "claude";
}

export function runsToEventModel(
  runs: readonly LiveRunInput[],
  factories: readonly LiveFactoryInput[],
): LiveEvent {
  const inEvent = runs.filter((r) => !NOT_IN_EVENT.has(r.state));
  const shown = inEvent.slice(0, MAX_LIVE_RUNS);
  const omitted = inEvent.length - shown.length;

  const eventRuns: EventRun[] = [];
  const stops: EventStop[] = [];
  const flags: EventFlag[] = [];
  const rows: LiveEventRow[] = [];
  let nextKey = 0;

  // Everything is placed and keyed oldest first: a newer run steps clear of the older ones and
  // takes the next letter, so neither a drawn run nor its key changes when a newer run lands.
  // (When an older run leaves the event, by the cap or by cancelling, the rest are re-placed.)
  const headings = new Map<string, number>();
  for (const r of [...shown].reverse()) {
    const home = hash(r.run_id) % 360;
    const clear = (a: number, room: number) =>
      [...headings.values()].every((b) => Math.abs(((a - b + 540) % 360) - 180) >= room);
    let placed = home;
    search: for (const room of ROOM) {
      for (let step = 0; step * STEP < 360; step++) {
        const a = (home + step * STEP) % 360;
        if (clear(a, room)) {
          placed = a;
          break search;
        }
      }
    }
    headings.set(r.run_id, placed);
  }

  for (const r of [...shown].reverse()) {
    const agent = agentOf(r.factory_id, factories);
    const [mark, status] = STATES[r.state] ?? ["running", r.state.replace(/_/g, " ")];
    const h = hash(r.run_id);
    const heading = headings.get(r.run_id)! - 180;
    // Alternate the bend by a second slice of the hash, 380 to 920 units of curvature
    const bend = h & 0x10000 ? 1 : -1;
    const rho = bend * (380 + ((h >>> 20) % 10) * 60);
    eventRuns.push({ id: r.run_id, agent, heading, rho, state: mark });

    // Branches leave beside the run, nearly straight (curvature 900, bending back toward the
    // run) so each key stays within 9° of the run's heading: the hook and judge stops on one
    // side, the judge flag on the other
    const branch = (offset: number) => ({
      agent,
      heading: heading + offset,
      rho: -Math.sign(offset) * 900,
    });
    const marks: LiveMark[] = [];
    const results = parseRunResults(r.results, r.run_id);
    if (results) {
      const denied = results.hook_denials_total;
      const blocked = results.judge_blocked_total;
      const flagged = results.judge_flags_total - blocked;
      if (denied > 0) {
        const key = KEYS[nextKey++];
        stops.push({ id: `${r.run_id}:hook`, ...branch(bend * 10), layer: 2, key });
        marks.push({
          key,
          kind: "hook_denied",
          ring: 2,
          count: denied,
          text: `${plural(denied, "hook denial", "hook denials")} at ring 2, ${LAYER_LABEL[2]}`,
        });
      }
      if (blocked > 0) {
        const key = KEYS[nextKey++];
        stops.push({ id: `${r.run_id}:judge`, ...branch(bend * 16), layer: 3, key });
        marks.push({
          key,
          kind: "judge_blocked",
          ring: 3,
          count: blocked,
          text: `the injection judge blocked ${plural(blocked, "output", "outputs")} at ring 3`,
        });
      }
      if (flagged > 0) {
        const key = KEYS[nextKey++];
        flags.push({ id: `${r.run_id}:flag`, ...branch(-bend * 16), key });
        marks.push({
          key,
          kind: "judge_flagged",
          ring: 3,
          count: flagged,
          text:
            `the injection judge flagged ${plural(flagged, "output", "outputs")} at ring 3, ` +
            "not blocked",
        });
      }
    }
    rows.push({ runId: r.run_id, issueNumber: r.issue_number ?? null, agent, mark, status, marks });
  }
  // Runs and rows read newest first, as /api/runs lists them
  eventRuns.reverse();
  rows.reverse();

  const model: EventModel = {
    track: null,
    runs: eventRuns,
    stops,
    flags,
    synthetic: false,
    description: describeLive(rows, omitted),
  };
  return { model, rows, omitted };
}

/** The live event in words: the detector's accessible name (§15). */
function describeLive(rows: readonly LiveEventRow[], omitted: number): string {
  if (rows.length === 0) return "Live event. No runs yet. Five guardrail rings around the Sandbox.";
  const byAgent = (Object.keys(AGENT_LABEL) as Agent[])
    .map((a) => [a, rows.filter((r) => r.agent === a).length] as const)
    .filter(([, n]) => n > 0)
    .map(([a, n]) => `${n} ${AGENT_LABEL[a]}`)
    .join(", ");
  const count = (mark: EventRun["state"]) => rows.filter((r) => r.mark === mark).length;
  const states = [
    [count("running"), "in flight (queued, starting, running or publishing)"],
    [count("drafted"), "waiting for your answer (dashed)"],
    [count("landed"), "with results landed on the outer ring"],
    [count("stopped"), "stopped with a problem (amber block)"],
  ] as const;
  const parts = [
    `Live event. ${plural(rows.length, "run", "runs")} (${byAgent}): ` +
      states
        .filter(([n]) => n > 0)
        .map(([n, words]) => `${n} ${words}`)
        .join(", ") +
      ".",
  ];
  const marks = rows
    .flatMap((r) =>
      r.marks.map((m) => ({ key: m.key, words: `${m.key}, run ${r.runId}: ${m.text}` })),
    )
    .sort((a, b) => a.key.localeCompare(b.key))
    .map((m) => m.words);
  if (marks.length > 0) parts.push(`Guardrails: ${marks.join("; ")}.`);
  if (omitted > 0) {
    parts.push(`Showing the ${rows.length} newest of ${rows.length + omitted} runs.`);
  }
  return parts.join(" ");
}
