import type { FakeRun, RunStep, World } from "./scenarios.fake";
import { shippedResults } from "./scenarios.fake";

/**
 * The `firstRun` scenario's first session (Floorplan S6, #224, spec §2.9): a run the owner
 * approves goes to a Sandbox, works, stops once to ask the owner to allow a blocked command (the
 * tutorial's "Step in"), and once that is decided publishes PR #1. So the whole tutorial can be
 * walked on `#floor?fake=firstRun`: connect, ask, approve, watch, step in, collect.
 */

/** The blocked command it asks about; its sha256 is the real one, so the browser re-hash passes. */
export const FIRST_SESSION_ASK = {
  tool: "Bash",
  command: "rm -rf ./build",
  command_sha256: "83686d6301f2173b6c8dc1af9a53da1c300502f9b9d0ac7b8c7ee202b04c1992",
  reason: "clear the stale build before the tests run",
} as const;

/** The steps of a first-session run queued `at` ms into the scenario. */
export function firstSessionScript(at: number, repo: string): RunStep[] {
  return [
    { at: at + 2000, state: "dispatched", event: { type: "dispatched", text: "Sandbox starting" } },
    { at: at + 5000, state: "running", event: { type: "run_started", text: "Agent started" } },
    { at: at + 8000, event: { type: "tool_call", text: "", command: `git clone --depth 1 ${repo}` } },
    { at: at + 11000, event: { type: "tool_output", text: "Cloned; reading the repository" } },
    { at: at + 14000, state: "awaiting_input", ask: true, event: { type: "hook_denied", text: `Blocked: ${FIRST_SESSION_ASK.command}` } },
    // Held here until the owner decides; the rest is re-timed from the decision
    { at: at + 16000, state: "running", event: { type: "tool_call", text: "", command: "pytest -q" } },
    { at: at + 19000, event: { type: "tool_output", text: "12 passed in 3.1s" } },
    { at: at + 22000, state: "publishing", event: { type: "publishing", text: "Checking the bundle before the pull request" } },
    {
      at: at + 28000,
      state: "in_review",
      pr_url: `https://github.com/${repo}/pull/1`,
      results: shippedResults("Opened PR #1 with the evidence pack"),
      event: { type: "pr_opened", text: "Opened PR #1" },
    },
  ];
}

const heldSince = new WeakMap<FakeRun, number>();

/** The run stops to ask: one blocked call waiting for the owner, as pf-guard's pause looks live. */
export function askOwner(world: World, run: FakeRun, elapsed: number): void {
  world.attention.push({
    kind: "awaiting_input",
    id: run.run_id,
    run_id: run.run_id,
    factory_id: run.factory_id,
    question: "I need to clear the stale build directory before the tests.",
    approvals: [{ request_id: (world.seq += 1), ...FIRST_SESSION_ASK, approvable: true, status: "pending" }],
  });
  heldSince.set(run, elapsed);
}

/**
 * True while the run waits on the owner. Once the call is decided it goes on: allowed, the rest
 * of its script runs from now; denied, it stops.
 */
export function holdForOwner(world: World, run: FakeRun, elapsed: number): boolean {
  const since = heldSince.get(run);
  if (since === undefined) return false;
  const item = world.attention.find((i) => i.kind === "awaiting_input" && i.run_id === run.run_id);
  const calls = item?.approvals ?? [];
  if (calls.some((c) => c.status === "pending")) return true;
  heldSince.delete(run);
  world.attention = world.attention.filter((i) => i !== item);
  if (calls.some((c) => c.status === "rejected")) {
    run.state = "failed";
    run.summary = `Stopped: you denied ${FIRST_SESSION_ASK.command}.`;
    run.script = [];
    return true;
  }
  for (const step of run.script) step.at += elapsed - since;
  return false;
}
