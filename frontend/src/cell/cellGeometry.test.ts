import { describe, expect, it } from "vitest";
import { polar } from "../home/eventDisplay/geometry";
import { BAND, RINGS, layoutCell, lineLength, linePoint, reachRadius } from "./cellGeometry";
import type { CellModel } from "./runToCellModel";

// Floorplan S8 (#227): the Cell's numbers, which the SVG CellGlyph and the WebGL scene share.

const model = (over: Partial<CellModel> = {}): CellModel => ({
  agent: "claude",
  heading: -40,
  rho: -64,
  progress: 3,
  started: true,
  waiting: false,
  guards: { hook: false, judgeBlocked: false, judgeFlagged: false },
  block: null,
  finished: false,
  description: "",
  ...over,
});

const distance = (a: [number, number], b: [number, number]) => Math.hypot(a[0] - b[0], a[1] - b[1]);

describe("Cell geometry", () => {
  it("maps progress onto the rings: the core at 0, ring n at n, the band at 6, linear between", () => {
    expect([0, 1, 2, 3, 4, 5, 6].map(reachRadius)).toEqual([0, ...RINGS, BAND.inner]);
    expect(reachRadius(2.5)).toBe((RINGS[1] + RINGS[2]) / 2);
    expect([reachRadius(-1), reachRadius(9)]).toEqual([0, BAND.inner]);
  });

  it("draws the line to its reach, puts each guardrail mark where the line crosses its ring, and the block where it ends", () => {
    const layout = layoutCell(
      model({ progress: 4, guards: { hook: true, judgeBlocked: true, judgeFlagged: true }, block: "stopped" }),
    );
    const path = layout.path!;
    expect(Math.hypot(...path.end)).toBeCloseTo(RINGS[3], 6);
    expect(layout.guards.map((g) => [g.part, g.radius])).toEqual([
      ["hook", RINGS[1]],
      ["judge-blocked", RINGS[2]],
      ["judge-flagged", RINGS[2] + 2.5],
    ]);
    // The mark's centre is on the line, exactly: the line's own point at that radius
    for (const guard of layout.guards.slice(0, 2)) {
      const onLine = linePoint(-40, -64, lineLength(-64, guard.radius));
      expect(distance(onLine, polar(guard.radius, guard.angle))).toBeLessThan(1e-6);
    }
    expect(layout.block).toMatchObject({ part: "stopped", angle: path.endAngle });
    // The point a given arc length out is the same line (the WebGL scene grows it by length)
    expect(distance(linePoint(-40, -64, path.length), path.end)).toBeLessThan(1e-6);
    // Queued: no line, no head
    expect(layoutCell(model({ progress: 0, started: false })).path).toBeNull();
  });
});
