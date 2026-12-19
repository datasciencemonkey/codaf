/**
 * The event display's data (design spec §8.2). One request at the centre; each run is a curved
 * line out to the run folder; each stopped action is a short branch ending at the guardrail ring
 * that stopped it. The same model feeds the SVG renderer now and the WebGL renderer later.
 */

export type Agent = "claude" | "codex";
export type Track = "connected_isv" | "mcpm" | "built_on" | "delta_sharing";

/**
 * One run. `heading` in degrees (0° right, negative upward); `rho`: signed curvature radius.
 * `stopped` (#169, the workstation's live event) is a run that ended in a problem state, such as
 * failed or needs you: an amber block stands where its results would have landed.
 */
export interface EventRun {
  id: string;
  agent: Agent;
  heading: number;
  rho: number;
  state: "drafted" | "running" | "landed" | "stopped";
}

/** One action a guardrail stopped: layer 2 is the locked hooks, layer 3 the injection judge. */
export interface EventStop {
  id: string;
  agent: Agent;
  heading: number;
  rho: number;
  layer: 2 | 3;
  /** The letter drawn beside its bars and repeated in the readout ("A", "B"). */
  key: string;
}

/**
 * An output the injection judge flagged without blocking (0.8 to 0.9, owner decision 2026-12-19):
 * a branch to ring 3 ending in amber outline bars, so it never reads as a stop (#169).
 */
export interface EventFlag {
  id: string;
  agent: Agent;
  heading: number;
  rho: number;
  key: string;
}

export interface EventModel {
  /** The pressed validation track, whose quadrant is highlighted. */
  track: Track | null;
  runs: EventRun[];
  stops: EventStop[];
  /** True for the illustrative Home event: its data is made up and must be labelled so. */
  synthetic: boolean;
  /**
   * Judge flags (#169). Optional: Home and Launch have none. `describeEvent` does not word flags
   * or `stopped` runs, so a caller that draws them passes `description` (the live event does).
   */
  flags?: EventFlag[];
  /**
   * The accessible name, from a caller that knows more than the marks say (#169: the live event
   * knows a dashed run is waiting for an answer, not drafted). Absent: `describeEvent` words it.
   */
  description?: string;
}

/** The four validation tracks in quadrant order (§3): upper right, upper left, lower left, then
 * lower right. */
export const TRACKS: readonly { id: Track; label: string }[] = [
  { id: "connected_isv", label: "Connected ISV" },
  { id: "mcpm", label: "MCPM" },
  { id: "built_on", label: "Built-On" },
  { id: "delta_sharing", label: "Delta Sharing" },
];

export const AGENT_LABEL: Record<Agent, string> = { claude: "Claude Code", codex: "Codex" };

/** What each guardrail ring is (§3). */
export const LAYER_LABEL: Record<1 | 2 | 3 | 4 | 5, string> = {
  1: "no app reach",
  2: "locked hooks",
  3: "injection judge",
  4: "tracing and audit",
  5: "Unity Catalog grants and Gateway policies",
};

/** Home's fixed illustration (§8.1 table, §6.2 readout). Synthetic: no such runs happened. */
export const ILLUSTRATIVE_EVENT: EventModel = {
  track: "connected_isv",
  runs: [
    { id: "run-1", agent: "claude", heading: -78, rho: 520, state: "landed" },
    { id: "run-2", agent: "claude", heading: -52, rho: -430, state: "landed" },
    { id: "run-3", agent: "codex", heading: -34, rho: 610, state: "landed" },
    { id: "run-4", agent: "claude", heading: -14, rho: -380, state: "landed" },
    { id: "run-5", agent: "codex", heading: -66, rho: -900, state: "landed" },
  ],
  stops: [
    { id: "stop-a", agent: "claude", heading: -6, rho: 150, layer: 2, key: "A" },
    { id: "stop-b", agent: "codex", heading: -96, rho: -170, layer: 3, key: "B" },
  ],
  synthetic: true,
};

/** Launch's detector: rings, quadrants and labels only, until there is something true to show. */
export const EMPTY_EVENT: EventModel = { track: null, runs: [], stops: [], synthetic: false };

export interface EventSummary {
  runs: Record<Agent, number>;
  landed: number;
  drafted: number;
  stops: EventStop[];
}

/** The counts the readout lists and the accessible name states. */
export function summarizeEvent(model: EventModel): EventSummary {
  const runs: Record<Agent, number> = { claude: 0, codex: 0 };
  for (const run of model.runs) runs[run.agent] += 1;
  return {
    runs,
    landed: model.runs.filter((r) => r.state === "landed").length,
    drafted: model.runs.filter((r) => r.state === "drafted").length,
    stops: model.stops,
  };
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The event in words: the detector's accessible name (§15). */
export function describeEvent(model: EventModel): string {
  if (model.description) return model.description;
  const s = summarizeEvent(model);
  const total = model.runs.length;
  const parts: string[] = [];
  parts.push(model.synthetic ? "Illustrative run, synthetic data." : "Event display.");
  if (total === 0) {
    parts.push(`Five guardrail rings around the Sandbox.${s.stops.length ? "" : " No runs yet."}`);
  } else {
    const byAgent = (Object.keys(s.runs) as Agent[])
      .filter((a) => s.runs[a] > 0)
      .map((a) => `${s.runs[a]} ${AGENT_LABEL[a]}`)
      .join(", ");
    parts.push(
      `One request starts ${plural(total, "coding-agent run", "coding-agent runs")} ` +
        `(${byAgent}) through five guardrail rings.`,
    );
    if (s.drafted > 0)
      parts.push(`${plural(s.drafted, "run is", "runs are")} drafted, not yet approved.`);
  }
  if (s.stops.length > 0) {
    const each = s.stops
      .map((x) => `${x.key} at layer ${x.layer}, ${LAYER_LABEL[x.layer]}`)
      .join("; ");
    parts.push(`${plural(s.stops.length, "action", "actions")} stopped: ${each}.`);
  }
  if (s.landed > 0) {
    parts.push(`Results landed on the outer ring for ${plural(s.landed, "run", "runs")}.`);
  }
  const track = TRACKS.find((t) => t.id === model.track);
  if (track) parts.push(`${track.label} track highlighted.`);
  return parts.join(" ");
}
