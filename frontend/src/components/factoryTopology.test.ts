import { describe, expect, it } from "vitest";
import {
  FABRIC_HEIGHT,
  branchJunctionX,
  branchPoints,
  buildTopology,
  layoutTopology,
  runCapacity,
} from "./factoryTopology";

const healthy = {
  workerPaused: false,
  authState: "RUNNING",
  githubLogin: "datasciencemonkey",
  runs: [],
};

describe("buildTopology", () => {
  it("maps a healthy workstation to a linked, flowing fabric", () => {
    const topo = buildTopology(healthy);

    expect(topo.hub).toMatchObject({ label: "Control Plane", detail: "Worker active", flowing: true });
    expect(topo.upstream.map((n) => n.label)).toEqual(["Genie One", "Unity Gateway", "GitHub"]);
    expect(topo.upstream.every((n) => n.linked && n.flowing && n.tone === "ok")).toBe(true);
    expect(topo.upstream[2].detail).toBe("datasciencemonkey");
    expect(topo.runs).toHaveLength(1);
    expect(topo.runs[0]).toMatchObject({ kind: "slot", label: "No runs in flight", linked: false });
    expect(topo.summary).toBe(
      "Worker active · no runs in flight · Genie One, Unity Gateway and GitHub connected"
    );
  });

  it("stops every flow when the worker is paused without dropping established links", () => {
    const topo = buildTopology({
      ...healthy,
      workerPaused: true,
      runs: [{ run_id: "run-1", target: "sandbox", state: "running" }],
    });

    expect(topo.paused).toBe(true);
    expect(topo.hub).toMatchObject({ detail: "Worker paused", tone: "warn", flowing: false });
    expect(topo.upstream.every((n) => n.linked && !n.flowing)).toBe(true);
    expect(topo.runs[0]).toMatchObject({ linked: true, flowing: false, tone: "ok" });
    // `active` survives the pause, so the scene can ease packets to rest instead of dropping them
    expect(topo.upstream.every((n) => n.active)).toBe(true);
    expect(topo.runs[0].active).toBe(true);
    expect(topo.summary.startsWith("Worker paused · 1 run in flight")).toBe(true);
  });

  it("marks Databricks-backed services as unlinked until the session is RUNNING", () => {
    const expired = buildTopology({ ...healthy, authState: "EXPIRED", githubLogin: null });
    expect(expired.upstream.map((n) => [n.tone, n.linked, n.detail])).toEqual([
      ["warn", false, "Needs Databricks sign-in"],
      ["warn", false, "Needs Databricks sign-in"],
      ["warn", false, "Sign in required"],
    ]);
    expect(expired.summary.endsWith("0 of 3 services connected")).toBe(true);

    const loading = buildTopology({ ...healthy, authState: "LOADING" });
    expect(loading.upstream[0]).toMatchObject({ tone: "idle", linked: false, detail: "Checking session" });
  });

  it("drops settled runs, tones the rest by state, and only flows executing ones", () => {
    const topo = buildTopology({
      ...healthy,
      runs: [
        { run_id: "r-done", target: "sandbox", state: "done" },
        { run_id: "r-cancel", target: "sandbox", state: "cancelled" },
        { run_id: "r-run", target: "sandbox", state: "running" },
        { run_id: "r-ask", target: "in_app", state: "awaiting_input" },
        { run_id: "r-fail", target: "sandbox", state: "needs_human" },
      ],
    });

    expect(topo.runs.map((n) => [n.label, n.tone, n.active, n.flowing])).toEqual([
      ["r-run", "ok", true, true],
      ["r-ask", "warn", false, false],
      ["r-fail", "err", false, false],
    ]);
    expect(topo.runs[1].detail).toBe("in_app · awaiting input");
    expect(topo.summary).toContain("3 runs in flight");
  });

  it("never counts a failed run as in flight (#101)", () => {
    const topo = buildTopology({
      ...healthy,
      runs: [
        { run_id: "r-failed", target: "in_app", state: "failed" },
        { run_id: "r-run", target: "sandbox", state: "running" },
      ],
    });

    expect(topo.runs.map((n) => n.label)).toEqual(["r-run"]);
    expect(topo.summary).toContain("1 run in flight");

    const onlyFailed = buildTopology({
      ...healthy,
      runs: [{ run_id: "r-failed", target: "in_app", state: "failed" }],
    });
    expect(onlyFailed.runs[0]).toMatchObject({ kind: "slot", label: "No runs in flight" });
    expect(onlyFailed.summary).toContain("no runs in flight");
  });

  it("folds runs beyond capacity into a single overflow node", () => {
    const runs = Array.from({ length: 6 }, (_, i) => ({
      run_id: `run-${i}`,
      target: "sandbox",
      state: "running",
    }));
    const topo = buildTopology({ ...healthy, runs, maxRuns: 3 });

    expect(topo.runs.map((n) => n.label)).toEqual(["run-0", "run-1", "+4 more"]);
    expect(topo.runs[2]).toMatchObject({ kind: "slot", detail: "runs in flight" });
  });
});

describe("layoutTopology", () => {
  const runs = Array.from({ length: 4 }, (_, i) => ({
    run_id: `run-${i}`,
    target: "sandbox",
    state: "running",
  }));

  it.each([724, 1024, 1440])("keeps every node and label inside a %ipx strip", (width) => {
    const topo = buildTopology({ ...healthy, runs, maxRuns: runCapacity(width) });
    const placed = layoutTopology(topo, width);

    expect(placed.height).toBe(FABRIC_HEIGHT);
    for (const node of [placed.hub, ...placed.upstream, ...placed.runs]) {
      expect(node.x).toBeGreaterThan(0);
      expect(node.labelX + node.labelWidth).toBeLessThanOrEqual(width);
      expect(node.y).toBeGreaterThan(0);
      expect(node.y).toBeLessThan(placed.height);
    }
    // Labels in a row never run into the next node of the same row
    for (const row of [placed.upstream, placed.runs]) {
      for (let i = 0; i < row.length - 1; i += 1) {
        expect(row[i].labelX + row[i].labelWidth).toBeLessThan(row[i + 1].x);
      }
    }
  });

  it("puts services above the trunk (far) and runs below it (near)", () => {
    const placed = layoutTopology(buildTopology({ ...healthy, runs }), 1024);

    expect(placed.upstream.every((n) => n.y < placed.trunkY && n.depth < 0)).toBe(true);
    expect(placed.runs.every((n) => n.y > placed.trunkY && n.depth > 0)).toBe(true);
    expect(placed.hub).toMatchObject({ y: placed.trunkY, depth: 0, labelSide: "below" });
  });

  it("fits fewer run slots on narrower strips", () => {
    expect(runCapacity(724)).toBe(3);
    expect(runCapacity(1024)).toBe(4);
    expect(runCapacity(560)).toBe(2);
  });

  it("routes a branch from the trunk through a rounded corner into the node", () => {
    const placed = layoutTopology(buildTopology(healthy), 1024);
    const node = placed.upstream[0];
    const points = branchPoints(node, placed.trunkY);

    expect(points[0]).toMatchObject({ y: placed.trunkY, t: 0 });
    expect(points[0].x).toBeCloseTo(branchJunctionX(node, placed.trunkY));
    const last = points[points.length - 1];
    expect(last.x).toBe(node.x);
    expect(last.y).toBeGreaterThan(node.y); // stops short of the node glyph
    expect(last.t).toBe(1);
    // t is monotonic so depth easing and packets never run backwards
    for (let i = 1; i < points.length; i += 1) {
      expect(points[i].t).toBeGreaterThanOrEqual(points[i - 1].t);
    }
  });
});
