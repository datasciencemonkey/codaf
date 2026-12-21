import { describe, expect, it } from "vitest";
import { BEAT_MS, DUR, EASE_OUT, EASE_SNAP, planMotion, type Box, type FlipNode, type FloorSnapshot } from "./floorMotion";

// Floorplan spec §4 (#228). The planner is pure: two snapshots of the Floor's `[data-flip]`
// blocks, taken either side of one commit, in; what to play, out. What it looks like is checked
// in real Chrome (tests/test_e2e_floor_cuj.py and the captures in the PR).

const VIEW: Box = { x: 0, y: 0, w: 1440, h: 900 };
const box = (y: number, h = 40): Box => ({ x: 0, y, w: 720, h });

function snap(nodes: (Partial<FlipNode> & { key: string })[], counts: Record<string, number> = {}): FloorSnapshot {
  return {
    viewport: VIEW,
    nodes: new Map(nodes.map((n) => [n.key, { kind: "block", parent: null, rect: null, ...n }])),
    counts: new Map(Object.entries(counts)),
  };
}

const empty = new Map<string, Box | null>();

describe("the clock and the curves (§4.1 #3)", () => {
  it("is one 70 ms beat, CSS's --ease-out, and the --ease-snap overshoot", () => {
    expect(BEAT_MS).toBe(70);
    expect(DUR).toEqual({ 1: 0.14, 2: 0.28, 3: 0.42, 4: 0.7 });
    expect(EASE_OUT(0)).toBe(0);
    expect(EASE_OUT(1)).toBe(1);
    // Values from an independent bisection of the same Bézier
    for (const [x, y] of [
      [0.1, 0.49439],
      [0.25, 0.82562],
      [0.5, 0.97178],
      [0.75, 0.99768],
    ]) {
      expect(EASE_OUT(x)).toBeCloseTo(y, 4);
    }
    // The snap goes past its end once and comes back
    expect(Math.max(...[0.5, 0.6, 0.7, 0.8].map(EASE_SNAP))).toBeGreaterThan(1);
  });
});

describe("planMotion", () => {
  it("slides what moved from where it was, a child by its own share of the move", () => {
    const before = snap([
      { key: "section:working", kind: "section", rect: box(300, 200) },
      { key: "run:a", kind: "bay", parent: "section:working", rect: box(340, 80) },
      { key: "run:b", kind: "bay", parent: "section:working", rect: box(420, 80) },
    ]);
    const after = snap([
      { key: "section:working", kind: "section", rect: box(200, 120) },
      { key: "run:b", kind: "bay", parent: "section:working", rect: box(240, 80) },
    ]);
    const plan = planMotion(before, after, empty);
    // The section rose 100 px; inside it, b rose another 80 (a left)
    expect(plan.slides).toEqual([
      { key: "section:working", dx: 0, dy: 100, delay: 0, duration: DUR[2] },
      { key: "run:b", dx: 0, dy: 80, delay: 0, duration: DUR[2] },
    ]);
  });

  it("flies every block still in flight on from where it is, on one timing, so siblings stay in step", () => {
    const before = snap([
      // Mid-snap: scaled, not translated, so it is left to land
      { key: "card:a", kind: "receipt", rect: box(100, 44), offset: { x: 0, y: 0 } },
      // Still sliding from the last commit, and moved again by this one
      { key: "section:shipped", kind: "section", rect: box(300), offset: { x: 0, y: 60 } },
      // Still sliding from the last commit, not moved by this one
      { key: "section:working", kind: "section", rect: box(200), offset: { x: 0, y: 40 } },
    ]);
    const after = snap([
      { key: "card:a", kind: "receipt", rect: box(100, 44) },
      { key: "section:shipped", kind: "section", rect: box(380) },
      { key: "section:working", kind: "section", rect: box(200) },
    ]);
    expect(planMotion(before, after, empty).slides).toEqual([
      { key: "section:shipped", dx: 0, dy: -20, delay: 0, duration: DUR[2] },
      { key: "section:working", dx: 0, dy: 40, delay: 0, duration: DUR[2] },
    ]);
    // A commit that moves nothing leaves every flight to land as it was
    expect(planMotion(before, snap([...before.nodes.values()].map((n) => ({ ...n, offset: undefined }))), empty).slides).toEqual([]);
  });

  it("collapses a decided card into its receipt as what was under it closes the gap: an approve snaps, a deny does not", () => {
    const card = (k: string, y: number) => ({ key: k, kind: "card", parent: "section:needs", rect: box(y, 200) });
    const before = snap([card("card:p", 100), card("card:c", 312), { key: "section:working", kind: "section", rect: box(560) }]);
    const after = snap([
      { key: "card:p", kind: "receipt", parent: "section:needs", rect: box(100, 44), verb: "approved", launched: ["new"] },
      { key: "card:c", kind: "receipt", parent: "section:needs", rect: box(156, 44), verb: "denied" },
      { key: "section:working", kind: "section", rect: box(248) },
    ]);
    const plan = planMotion(before, after, empty);
    expect(plan.collapses).toEqual([
      { key: "card:p", from: box(100, 200), snap: true },
      { key: "card:c", from: box(312, 200), snap: false },
    ]);
    // What sat under the cards closes the gap at once, while the receipt snaps
    expect(plan.slides.find((s) => s.key === "section:working")).toEqual({
      key: "section:working",
      dx: 0,
      dy: 312,
      delay: 0,
      duration: DUR[2],
    });
    // The runs this decision launched remember the card they came from
    expect(plan.launches).toEqual([{ runId: "new", from: box(100, 200) }]);
    expect(plan.pace).toBe(DUR[2]);
  });

  it("spawns a launched run's bay from its card; a run nobody here launched just appears", () => {
    const before = snap([{ key: "section:working", kind: "section", rect: box(300) }]);
    const after = snap([
      { key: "section:working", kind: "section", rect: box(300) },
      { key: "run:new", kind: "bay", parent: "section:working", rect: box(340, 80) },
      { key: "run:other", kind: "bay", parent: "section:working", rect: box(420, 80) },
    ]);
    const plan = planMotion(before, after, new Map([["new", box(100, 200)]]));
    expect(plan.spawns).toEqual([{ key: "run:new", from: box(100, 200), delay: 0 }]);
  });

  it("ships a run that moved from Working to Shipped: one sweep per refresh, a beat apart", () => {
    const before = snap(
      [
        { key: "run:a", kind: "bay", rect: box(300, 80) },
        { key: "run:b", kind: "bay", rect: box(380, 80) },
      ],
      { "section:shipped": 4 }
    );
    const after = snap(
      [
        { key: "run:b", kind: "shipped", rect: box(520) },
        { key: "run:a", kind: "shipped", rect: box(480) },
      ],
      { "section:shipped": 6 }
    );
    const plan = planMotion(before, after, empty);
    // The upper row (the newest) gets the one sweep
    expect(plan.ships).toEqual([
      { key: "run:a", sweep: true, delay: 0 },
      { key: "run:b", sweep: false, delay: BEAT_MS / 1000 },
    ]);
    expect(plan.pace).toBe(DUR[3]);
    expect(plan.slides.every((s) => s.duration === DUR[3])).toBe(true);
    expect(plan.ticks).toEqual([{ key: "section:shipped", up: true }]);
  });

  it("marks the owner's turn: a bay whose run now needs them, and each card that just arrived", () => {
    const before = snap([
      { key: "run:a", kind: "bay", rect: box(300, 80) },
      { key: "card:q", kind: "card", rect: box(100, 120) },
      { key: "run:held", kind: "bay", rect: box(540, 80) },
    ]);
    const after = snap([
      { key: "run:a", kind: "bay", rect: box(440, 80), needs: "question" },
      // Held for GitHub (#258): the Next line's Connect is the one next action, not this bay
      { key: "run:held", kind: "bay", rect: box(680, 80), needs: "connect_github" },
      { key: "card:q", kind: "card", rect: box(100, 120) },
      { key: "card:new", kind: "card", rect: box(232, 120) },
      { key: "card:stopped:s", kind: "stop-card", rect: box(364, 60) },
    ]);
    const plan = planMotion(before, after, empty);
    expect(plan.turns).toEqual(["run:a", "card:new"]);
    // Needs you grows by the new cards; a stopped run's card brings its amber edge instead
    expect(plan.grows).toEqual(["card:new", "card:stopped:s"]);
    expect(plan.stops).toEqual(["card:stopped:s"]);
  });

  it("marks a stop where the run's own row turned failed", () => {
    const before = snap([{ key: "run:a", kind: "stopped", rect: box(600), state: "running" }]);
    const after = snap([{ key: "run:a", kind: "stopped", rect: box(600), state: "failed" }]);
    expect(planMotion(before, after, empty).stops).toEqual(["run:a"]);
  });

  it("leaves out what is off-screen before and after: nothing is queued for later", () => {
    const before = snap([{ key: "run:a", kind: "bay", rect: box(1200, 80) }]);
    const after = snap([{ key: "run:a", kind: "bay", rect: box(1400, 80) }]);
    expect(planMotion(before, after, empty).slides).toEqual([]);
  });

  it("plans only the still cues when nothing was measured (reduced motion)", () => {
    const before = snap([{ key: "card:p", kind: "card" }, { key: "run:a", kind: "bay" }]);
    const after = snap([
      { key: "card:p", kind: "receipt", verb: "approved", launched: ["new"] },
      { key: "run:a", kind: "bay", needs: "command" },
      { key: "run:new", kind: "bay" },
    ]);
    const plan = planMotion(before, after, empty);
    expect(plan.slides).toEqual([]);
    expect(plan.collapses).toEqual([]);
    expect(plan.spawns).toEqual([{ key: "run:new", from: null, delay: 0 }]);
    expect(plan.turns).toEqual(["run:a"]);
  });
});
