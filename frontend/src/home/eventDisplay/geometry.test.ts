import { describe, expect, it } from "vitest";
import {
  RESULT_RADIUS,
  RUN_END_RADIUS,
  layoutEvent,
  moduleBand,
  quadrantSpan,
  ringRadius,
  runArc,
} from "./geometry";
import { ILLUSTRATIVE_EVENT, type Track } from "./model";

// Design spec §8.1. All values are SVG user units of the -410 -410 820 820 viewBox, centre 0,0,
// 0° pointing right and negative angles upward.

const radiusOf = ([x, y]: [number, number]) => Math.hypot(x, y);

describe("runArc: a circle arc leaving the centre at heading a with signed curvature rho", () => {
  // [heading, rho, end radius, expected end point, expected arc length, decimal places]
  const ROOT2 = 100 * Math.SQRT2;
  it.each([
    // A quarter turn of a radius-100 circle: positive rho bends clockwise (downward on screen)
    [0, 100, ROOT2, [100, 100], 50 * Math.PI, 6],
    // Negative rho bends the other way
    [0, -100, ROOT2, [100, -100], 50 * Math.PI, 6],
    // The heading rotates the whole arc about the centre
    [90, 100, ROOT2, [-100, 100], 50 * Math.PI, 6],
    // A huge curvature radius is a straight line along the heading (bowing 0.002 at 1e7)
    [-45, 1e7, 200, [200 * Math.SQRT1_2, -200 * Math.SQRT1_2], 200, 2],
    // An end radius the circle cannot reach stops just short of the far side, never NaN
    [0, 50, 300, [99.9 * Math.cos(Math.asin(0.999)), 99.9 * 0.999], 100 * Math.asin(0.999), 6],
    // rho 0 (no curvature given) is a straight line, never NaN
    [30, 0, 200, [200 * Math.cos(Math.PI / 6), 200 * Math.sin(Math.PI / 6)], 200, 6],
  ] as const)("heading %d, rho %d, to r=%d", (heading, rho, rEnd, end, length, places) => {
    const arc = runArc(heading, rho, rEnd);
    // 44 segments from the centre; the path data is the same polyline
    expect(arc.points).toHaveLength(45);
    expect(arc.points[0]).toEqual([0, 0]);
    expect(arc.points.at(-1)).toEqual(arc.end);
    expect(arc.d.startsWith("M0.0 0.0L")).toBe(true);
    expect(arc.end[0]).toBeCloseTo(end[0], places);
    expect(arc.end[1]).toBeCloseTo(end[1], places);
    expect(arc.length).toBeCloseTo(length, places);
  });
});

describe("the illustrative event (§8.1 table, §3 encodings)", () => {
  const { runs, stops } = layoutEvent(ILLUSTRATIVE_EVENT);
  const marks = [...runs, ...stops];

  // [agent, heading, rho, ends at radius, end angle range, mark drawn at the end]
  it.each([
    ["claude", -78, 520, RUN_END_RADIUS, [-90, 0], "result"],
    ["claude", -52, -430, RUN_END_RADIUS, [-90, 0], "result"],
    ["codex", -34, 610, RUN_END_RADIUS, [-90, 0], "result"],
    ["claude", -14, -380, RUN_END_RADIUS, [-90, 0], "result"],
    ["codex", -66, -900, RUN_END_RADIUS, [-90, 0], "result"],
    // Branch A: a Claude Code action denied by the locked hooks, ring 2, lower right
    ["claude", -6, 150, 172, [0, 90], "A"],
    // Branch B: a Codex read blocked by the injection judge, ring 3, upper left
    ["codex", -96, -170, 226, [-180, -90], "B"],
  ] as const)("%s at %d° / %d ends at r=%d", (agent, heading, rho, rEnd, [lo, hi], mark) => {
    const m = marks.find((x) => x.heading === heading && x.rho === rho);
    expect(m, `${heading}/${rho}`).toBeDefined();
    if (!m) return;
    expect(m.agent).toBe(agent);
    expect(radiusOf(m.arc.end)).toBeCloseTo(rEnd, 6);
    expect(m.arc.endAngle).toBeGreaterThan(lo);
    expect(m.arc.endAngle).toBeLessThan(hi);
    if (mark === "result") {
      // A landed result: one 28×18 block at radius 358, turned to the run's end angle
      expect("result" in m && m.result).toEqual({
        x: RESULT_RADIUS,
        y: -9,
        width: 28,
        height: 18,
        rotation: m.arc.endAngle,
      });
    } else {
      // A stopped action: two bars 44×13 and 27×13 from 2 units outside its ring, plus its key
      expect("bars" in m && m.key).toBe(mark);
      const bars = "bars" in m ? m.bars : [];
      expect(bars.map((b) => [b.x, b.width, b.height, b.rotation])).toEqual([
        [rEnd + 2, 44, 13, m.arc.endAngle],
        [rEnd + 2, 27, 13, m.arc.endAngle],
      ]);
    }
  });
});

describe("detector structure (§8.1)", () => {
  it.each([
    [1, 118, 16, 11],
    [2, 172, 22, 22],
    [3, 226, 28, 33],
    [4, 280, 34, 44],
    [5, 334, 40, 55],
  ])("ring %d: radius %d, module band of %d segments turned %d°", (n, r, segments, turn) => {
    expect(ringRadius(n as 1 | 2 | 3 | 4 | 5)).toBe(r);
    const band = moduleBand(n as 1 | 2 | 3 | 4 | 5);
    expect(band.radius).toBe(r + 10);
    expect(band.rotation).toBe(turn);
    expect(band.segments).toBe(segments);
    // 78 / 22 dash-to-gap, repeating `segments` times round the band's circumference
    const [on, off] = band.dashArray;
    expect(on / (on + off)).toBeCloseTo(0.78, 6);
    expect((on + off) * segments).toBeCloseTo(2 * Math.PI * (r + 10), 6);
    // The turn is drawn as a dash offset of the same arc length, not a rotate() transform, so
    // the band's bounding box stays its own circle (a rotated square's box is up to 41 % wider)
    expect(band.dashOffset).toBeCloseTo((-turn / 360) * 2 * Math.PI * (r + 10), 6);
  });

  // The four validation tracks own the four quadrants (§3)
  it.each([
    ["connected_isv", [-90, 0]],
    ["mcpm", [-180, -90]],
    ["built_on", [90, 180]],
    ["delta_sharing", [0, 90]],
  ] as [Track, [number, number]][])("%s is the quadrant %j", (track, span) => {
    expect(quadrantSpan(track)).toEqual(span);
  });
});
