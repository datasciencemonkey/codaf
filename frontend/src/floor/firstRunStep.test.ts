import { describe, expect, it } from "vitest";
import type { ApprovalView, RunView } from "../api/types";
import { firstRunGate, firstRunStep, type FirstRunFacts } from "./firstRunStep";

// Floorplan S6 (#224, spec §2.9): each tutorial station fills only from real state.

const run = (over: Partial<RunView> = {}): RunView =>
  ({
    run_id: "run_1",
    seq: 1,
    repo: "acme/connector",
    state: "queued",
    stage: "queued",
    pr: null,
    needs_you: null,
    omni_session: null,
    ...over,
  }) as RunView;

const approval = (over: Partial<ApprovalView>): ApprovalView =>
  ({ approval_id: "a1", kind: "command", status: "pending", run_id: null, ...over }) as ApprovalView;

const none: FirstRunFacts = { connected: false, ownerTurns: 0, agentAnswering: false, runs: [], pending: [], steppedIn: false };

const done = (facts: FirstRunFacts) =>
  Object.fromEntries(firstRunStep(facts).stations.map((s) => [s.id, s.done]));

describe("firstRunStep", () => {
  it("fills each station from its own real condition, in order", () => {
    const cases: [Partial<FirstRunFacts>, string | null][] = [
      [{}, "connect"],
      // Chatting before connecting is allowed; Connect still waits for both sign-ins
      [{ ownerTurns: 1 }, "connect"],
      [{ connected: true }, "ask"],
      [{ connected: true, ownerTurns: 1 }, "approve"],
      [{ connected: true, ownerTurns: 1, runs: [run({ state: "dispatched", stage: "sandbox" })] }, "watch"],
      [{ connected: true, ownerTurns: 1, runs: [run({ state: "running", stage: "working" })] }, "collect"],
      [{ connected: true, ownerTurns: 1, runs: [run({ state: "in_review", stage: "shipped", pr: { url: "u", number: 1, state: "open" } })] }, null],
    ];
    for (const [patch, current] of cases) {
      expect(firstRunStep({ ...none, ...patch }).current, JSON.stringify(patch)).toBe(current);
    }
    expect(done({ ...none, connected: true, ownerTurns: 1 })).toEqual({
      connect: true,
      ask: true,
      approve: false,
      watch: false,
      collect: false,
    });
  });

  it("adds Step in only when an approval for a run arises, and fills it once decided", () => {
    const working = run({ state: "awaiting_input", stage: "working" });
    const ask = approval({ run_id: "run_1" });
    const asked = firstRunStep({ ...none, connected: true, ownerTurns: 1, runs: [working], pending: [ask] });
    expect(asked.stations.map((s) => s.id)).toEqual(["connect", "ask", "approve", "watch", "step_in", "collect"]);
    expect(asked.current).toBe("step_in");
    expect(asked.ask).toBe(ask);

    const after = { ...none, connected: true, ownerTurns: 1, runs: [working], steppedIn: true };
    expect(done(after).step_in).toBe(true);
    expect(firstRunStep(after).current).toBe("collect");
    // A proposal is the Approve station's card, not a step in
    // A flag on the run's output is reviewed, not waited on: the run never stops for it
    const flagged = firstRunStep({ ...none, connected: true, ownerTurns: 1, runs: [working], pending: [approval({ kind: "flagged_content", run_id: "run_1" })] });
    expect(flagged.stations.some((s) => s.id === "step_in")).toBe(false);
    const proposal = approval({ kind: "run_proposal" });
    const drafted = firstRunStep({ ...none, connected: true, ownerTurns: 1, pending: [proposal] });
    expect(drafted.stations.some((s) => s.id === "step_in")).toBe(false);
    expect(drafted.proposal).toBe(proposal);
  });

  it("words the Next line for the step, and says when the agent is still drafting", () => {
    const line = (patch: Partial<FirstRunFacts>) => firstRunStep({ ...none, ...patch }).line;
    expect(line({})).toBe("Connect Databricks and GitHub to start.");
    expect(line({ connected: true })).toBe("Ask the agent to validate a repo.");
    expect(line({ connected: true, ownerTurns: 1, agentAnswering: true })).toBe("The agent is drafting a run.");
    expect(line({ connected: true, ownerTurns: 1, pending: [approval({ kind: "run_proposal" })] })).toBe(
      "Approve the run the agent drafted."
    );
    expect(line({ connected: true, ownerTurns: 1 })).toBe("Name a repo for the agent to validate.");
  });

  it("never says a stopped or cancelled first run is still going", () => {
    const at = (state: RunView["state"], stage: RunView["stage"]) => {
      const step = firstRunStep({ ...none, connected: true, ownerTurns: 1, runs: [run({ state, stage })] });
      return [step.ended, step.line];
    };
    expect(at("failed", "working")).toEqual(["stopped", "Your first run stopped."]);
    expect(at("cancelled", "queued")).toEqual(["cancelled", "Your first run was cancelled."]);
    expect(at("closed_unmerged", "shipped")).toEqual(["cancelled", "Your first run was cancelled."]);
    // A run still going is the one the tutorial follows, not an older one that stopped
    const both = firstRunStep({
      ...none,
      connected: true,
      ownerTurns: 1,
      runs: [run({ run_id: "run_2", state: "running", stage: "working" }), run({ state: "failed", stage: "working" })],
    });
    expect([both.run?.run_id, both.ended, both.line]).toEqual(["run_2", null, "Your first run is working."]);
  });
});

describe("firstRunGate", () => {
  const view = (runs: RunView[], shipped = 0) => ({ runs, shipped_total: shipped });

  it("shows the tutorial on an empty install and keeps it through its own first run", () => {
    expect(firstRunGate(null, null)).toBe("wait");
    expect(firstRunGate(null, view([]))).toBe("show");
    expect(firstRunGate("started", view([run()]))).toBe("show");
  });

  it("never shows it to an install that already has runs, nor after it ended", () => {
    expect(firstRunGate(null, view([run()]))).toBe("hide");
    expect(firstRunGate(null, view([], 3))).toBe("hide");
    expect(firstRunGate("done", view([]))).toBe("hide");
  });
});
