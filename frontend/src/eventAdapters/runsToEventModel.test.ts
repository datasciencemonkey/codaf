import { describe, expect, it } from "vitest";
import type { EventModel } from "../home/eventDisplay/model";
import {
  MAX_LIVE_RUNS,
  runsToEventModel,
  type LiveFactoryInput,
  type LiveRunInput,
} from "./runsToEventModel";

// #169: the workstation's live event display reads /api/runs and its `results` (#145, #156).

const FACTORIES: LiveFactoryInput[] = [
  { factory_id: "f-claude", config: { harness: "claude" } },
  { factory_id: "f-codex", config: { harness: "codex" } },
];

const results = (extra: Record<string, unknown> = {}) => ({
  outcome: "in_progress",
  hook_denials: [],
  hook_denials_total: 0,
  judge_flags: [],
  judge_flags_total: 0,
  judge_blocked_total: 0,
  ...extra,
});

const run = (id: string, state: string, extra: Partial<LiveRunInput> = {}): LiveRunInput => ({
  run_id: id,
  factory_id: "f-claude",
  issue_number: 7,
  state,
  ...extra,
});

interface Expected {
  /** [run id, agent, mark state] for every drawn run, in the API's order. */
  runs: [string, string, string][];
  /** [mark id, ring] for every stopped action. */
  stops?: [string, number][];
  /** Mark ids of the judge flags (amber outline at ring 3). */
  flags?: string[];
  /** Every drawn run's row status, as the text list says it. */
  status?: string[];
  /** How many runs the event leaves out. */
  omitted?: number;
  /** A fragment of the accessible name. */
  label?: string;
}

describe("runsToEventModel (#169)", () => {
  it.each<[string, LiveRunInput[], Expected]>([
    [
      "no runs: an empty detector",
      [],
      { runs: [], label: "Live event. No runs yet. Five guardrail rings around the Sandbox." },
    ],
    [
      "a landed result goes on the outer ring; the agent comes from the factory's harness",
      [run("r-done", "done"), run("r-pr", "in_review", { factory_id: "f-codex" })],
      {
        runs: [
          ["r-done", "claude", "landed"],
          ["r-pr", "codex", "landed"],
        ],
        status: ["Results landed", "Results landed, pull request open"],
        label: "2 runs (1 Claude Code, 1 Codex)",
      },
    ],
    [
      "runs in flight are solid lines with no block",
      ["queued", "dispatched", "running", "publishing"].map((s) => run(`r-${s}`, s)),
      {
        runs: ["queued", "dispatched", "running", "publishing"].map(
          (s) => [`r-${s}`, "claude", "running"] as [string, string, string],
        ),
        status: ["Queued", "Starting", "Running", "Publishing results"],
        label: "4 in flight (queued, starting, running or publishing)",
      },
    ],
    [
      "a run awaiting input is dashed",
      [run("r-ask", "awaiting_input")],
      {
        runs: [["r-ask", "claude", "drafted"]],
        status: ["Waiting for your answer"],
        label: "1 waiting for your answer (dashed)",
      },
    ],
    [
      "failed and needs-human runs are amber, never red",
      [run("r-fail", "failed"), run("r-human", "needs_human"), run("r-auth", "paused_auth")],
      {
        runs: [
          ["r-fail", "claude", "stopped"],
          ["r-human", "claude", "stopped"],
          ["r-auth", "claude", "stopped"],
        ],
        status: ["Failed", "Needs you", "Paused for sign-in"],
        label: "3 stopped with a problem (amber block)",
      },
    ],
    [
      "a hook denial is a stopped action at ring 2",
      [run("r-hook", "running", { results: results({ hook_denials_total: 2 }) })],
      {
        runs: [["r-hook", "claude", "running"]],
        stops: [["r-hook:hook", 2]],
        label: "A, run r-hook: 2 hook denials at ring 2, locked hooks",
      },
    ],
    [
      "a judge block is a stopped action at ring 3",
      [
        run("r-block", "done", {
          results: results({
            judge_flags: [{ tool: "Bash", probability: 0.97, blocked: true }],
            judge_flags_total: 1,
            judge_blocked_total: 1,
          }),
        }),
      ],
      {
        runs: [["r-block", "claude", "landed"]],
        stops: [["r-block:judge", 3]],
        label: "A, run r-block: the injection judge blocked 1 output at ring 3",
      },
    ],
    [
      "a judge flag (0.8 to 0.9) is an outline at ring 3, not a stop",
      [
        run("r-flag", "running", {
          results: results({
            judge_flags: [{ tool: "Read", probability: 0.84, blocked: false }],
            judge_flags_total: 1,
            judge_blocked_total: 0,
          }),
        }),
      ],
      {
        runs: [["r-flag", "claude", "running"]],
        flags: ["r-flag:flag"],
        label: "A, run r-flag: the injection judge flagged 1 output at ring 3, not blocked",
      },
    ],
    [
      "one run with all three gets three keyed marks, in ring order",
      [
        run("r-all", "failed", {
          factory_id: "f-codex",
          results: results({
            hook_denials_total: 1,
            judge_flags: [
              { tool: "Bash", probability: 0.95, blocked: true },
              { tool: "Read", probability: 0.82, blocked: false },
            ],
            judge_flags_total: 2,
            judge_blocked_total: 1,
          }),
        }),
      ],
      {
        runs: [["r-all", "codex", "stopped"]],
        stops: [
          ["r-all:hook", 2],
          ["r-all:judge", 3],
        ],
        flags: ["r-all:flag"],
        label: "A, run r-all: 1 hook denial at ring 2, locked hooks; B, run r-all",
      },
    ],
    [
      "cancelled and closed runs are not part of the live event",
      [run("r-x", "cancelled"), run("r-y", "closed_unmerged"), run("r-z", "running")],
      { runs: [["r-z", "claude", "running"]] },
    ],
    [
      "results that are not the API's shape draw no guardrail marks",
      [run("r-junk", "running", { results: { hook_denials_total: 3 } })],
      { runs: [["r-junk", "claude", "running"]], stops: [], flags: [] },
    ],
    [
      `only the ${MAX_LIVE_RUNS} newest runs are drawn`,
      Array.from({ length: MAX_LIVE_RUNS + 3 }, (_, i) => run(`r-${i}`, "done")),
      {
        runs: Array.from(
          { length: MAX_LIVE_RUNS },
          (_, i) => [`r-${i}`, "claude", "landed"] as [string, string, string],
        ),
        omitted: 3,
        label: `Showing the ${MAX_LIVE_RUNS} newest of ${MAX_LIVE_RUNS + 3} runs.`,
      },
    ],
  ])("%s", (_name, runs, expected) => {
    const { model, rows, omitted } = runsToEventModel(runs, FACTORIES);

    expect(model.synthetic).toBe(false);
    expect(model.track).toBeNull();
    expect(model.runs.map((r) => [r.id, r.agent, r.state])).toEqual(expected.runs);
    expect(model.stops.map((s) => [s.id, s.layer])).toEqual(expected.stops ?? []);
    expect((model.flags ?? []).map((f) => f.id)).toEqual(expected.flags ?? []);
    if (expected.status) expect(rows.map((r) => r.status)).toEqual(expected.status);
    expect(omitted).toBe(expected.omitted ?? 0);
    if (expected.label) expect(model.description).toContain(expected.label);

    // Every drawn run has one text-list row, and every keyed mark is listed under its run
    expect(rows.map((r) => r.runId)).toEqual(model.runs.map((r) => r.id));
    const keys = [...model.stops, ...(model.flags ?? [])].map((m) => m.key).sort();
    expect(rows.flatMap((r) => r.marks.map((m) => m.key)).sort()).toEqual(keys);
    // A newer run (with its own guardrail mark) never moves a drawn run or re-letters its keys,
    // and no two runs land on top of each other
    if (runs.length < MAX_LIVE_RUNS) {
      const newer = run("r-newer", "running", { results: results({ hook_denials_total: 1 }) });
      const later = runsToEventModel([newer, ...runs], FACTORIES).model;
      expect(later.runs.slice(1).map((r) => r.heading)).toEqual(model.runs.map((r) => r.heading));
      const keyOf = (m: EventModel) =>
        [...m.stops, ...(m.flags ?? [])]
          .map((x) => [x.id, x.key])
          .filter(([id]) => !id.startsWith("r-newer"));
      expect(keyOf(later)).toEqual(keyOf(model));
    }
    for (const a of model.runs) {
      for (const b of model.runs) {
        const gap = Math.abs(((((a.heading - b.heading) % 360) + 540) % 360) - 180);
        if (a !== b) expect(gap).toBeGreaterThanOrEqual(24);
      }
    }
  });
});
