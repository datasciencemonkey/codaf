/**
 * Detector geometry (design spec §8.1), ported from the drawing script in
 * docs/design/home-launch/reference.src.html. Pure numbers, no DOM: the SVG renderer draws it and
 * the WebGL renderer (package 5) builds its scene from the same values.
 *
 * Units are the reference's SVG user units: viewBox -410 -410 820 820, centre 0,0, angles in
 * degrees with 0° pointing right and negative angles upward (SVG's y axis points down).
 */
import type { EventFlag, EventModel, EventRun, EventStop, Track } from "./model";

export type Point = [number, number];
export type RingNumber = 1 | 2 | 3 | 4 | 5;

export const VIEW_BOX = "-410 -410 820 820";
/** The Sandbox the run executes in. */
export const CORE_RADIUS = 64;
/** Guardrail rings 1–5, inside out. */
export const RING_RADII: readonly number[] = [118, 172, 226, 280, 334];
/** The run folder: the band results land on. */
export const OUTER_BAND = { inner: 352, outer: 392 } as const;
/** Runs end just past the band's inner circle; result blocks start at 358. */
export const RUN_END_RADIUS = OUTER_BAND.inner + 2;
export const RESULT_RADIUS = OUTER_BAND.inner + 6;
/** Quadrant dividers reach past the band. Quadrant names sit on arcs at 404 (top) and 418. */
export const DIVIDER_RADIUS = OUTER_BAND.outer + 14;
export const LABEL_RADIUS = { top: 404, bottom: 418 } as const;

const rad = (deg: number) => (deg * Math.PI) / 180;
const deg = (r: number) => (r * 180) / Math.PI;
/** Coordinates in path data, one decimal as in the reference. */
const f = (n: number) => n.toFixed(1);

export function polar(r: number, angle: number): Point {
  return [r * Math.cos(rad(angle)), r * Math.sin(rad(angle))];
}

export function ringRadius(n: RingNumber): number {
  return RING_RADII[n - 1];
}

export interface Arc {
  /** The sampled arc, `steps + 1` points from the centre (the WebGL scene's line). */
  points: Point[];
  /** The same polyline as SVG path data. */
  d: string;
  /** Arc length, for drawing a run on with a dash offset. */
  length: number;
  end: Point;
  /** Angle of the end point seen from the centre: blocks and bars are turned to it. */
  endAngle: number;
}

/**
 * One run: a circle arc that leaves the centre at `heading` with signed curvature radius `rho`
 * and stops where it crosses radius `rEnd`. A chord of the arc's circle from the centre reaches
 * radius c = 2|rho|·sin(s / 2|rho|), so the arc length to `rEnd` is s = 2|rho|·asin(rEnd / 2|rho|),
 * clamped so an unreachable radius stops just short of the far side rather than going NaN.
 */
export function runArc(heading: number, rho: number, rEnd: number, steps = 44): Arc {
  const ar = Math.abs(rho);
  // No curvature (or none given) is a straight line, not a division by zero
  const straight = !(ar > 0 && Number.isFinite(ar));
  const sign = rho < 0 ? -1 : 1;
  const length = straight ? rEnd : 2 * ar * Math.asin(Math.min(0.999, rEnd / (2 * ar)));
  const ca = Math.cos(rad(heading));
  const sa = Math.sin(rad(heading));
  const points: Point[] = [];
  for (let i = 0; i <= steps; i++) {
    const t = (length * i) / steps;
    const x = straight ? t : ar * Math.sin(t / ar);
    const y = straight ? 0 : sign * ar * (1 - Math.cos(t / ar));
    points.push([x * ca - y * sa, x * sa + y * ca]);
  }
  const end = points[steps];
  const d = points.map(([x, y], i) => `${i ? "L" : "M"}${f(x)} ${f(y)}`).join("");
  return { points, d, length, end, endAngle: deg(Math.atan2(end[1], end[0])) };
}

/** A rectangle in a frame turned `rotation` degrees about the centre. */
export interface Placement {
  x: number;
  y: number;
  width: number;
  height: number;
  rotation: number;
}

/**
 * The segmented module band of ring n: a 13-unit stroke at radius + 10, dashed into 10 + 6n
 * segments, turned 11n degrees. `dashOffset` is that turn as a stroke-dashoffset (the same
 * picture as rotate(), but the circle's bounding box stays its own, so layout probes see the
 * real extent rather than a rotated square's).
 */
export function moduleBand(n: RingNumber): {
  radius: number;
  dashArray: [number, number];
  rotation: number;
  dashOffset: number;
  segments: number;
} {
  const radius = ringRadius(n) + 10;
  const circumference = 2 * Math.PI * radius;
  const segments = 10 + 6 * n;
  const segment = circumference / segments;
  const rotation = 11 * n;
  return {
    radius,
    segments,
    dashArray: [segment * 0.78, segment * 0.22],
    rotation,
    dashOffset: (-rotation / 360) * circumference,
  };
}

/** Where ring n's number sits: just right of the bottom of the ring. */
export function ringNumberAt(n: RingNumber): Point {
  const [x, y] = polar(ringRadius(n) + 3, 90);
  return [x + 5, y + 13];
}

/** The 48 radial dividers of the outer band, one every 7.5°. */
export function bandDividers(): string[] {
  return Array.from({ length: 48 }, (_, k) => {
    const a = polar(OUTER_BAND.inner, k * 7.5);
    const b = polar(OUTER_BAND.outer, k * 7.5);
    return `M${f(a[0])} ${f(a[1])}L${f(b[0])} ${f(b[1])}`;
  });
}

/** The dotted quadrant dividers at 0°, 90°, 180° and 270°, from the core out. */
export function quadrantDividers(): string[] {
  return [0, 90, 180, 270].map((a) => {
    const p = polar(CORE_RADIUS, a);
    const q = polar(DIVIDER_RADIUS, a);
    return `M${f(p[0])} ${f(p[1])}L${f(q[0])} ${f(q[1])}`;
  });
}

const QUADRANT: Record<Track, [number, number]> = {
  connected_isv: [-90, 0],
  mcpm: [-180, -90],
  built_on: [90, 180],
  delta_sharing: [0, 90],
};

/** The angle span [from, to] of a validation track's quadrant (§3). */
export function quadrantSpan(track: Track): [number, number] {
  return QUADRANT[track];
}

/** The pressed track's highlight: its quadrant between the core and the band's outer circle. */
export function quadrantPath(track: Track): string {
  const [a0, a1] = quadrantSpan(track);
  const R = OUTER_BAND.outer;
  const r = CORE_RADIUS;
  const p0 = polar(R, a0);
  const p1 = polar(R, a1);
  const q0 = polar(r, a1);
  const q1 = polar(r, a0);
  return (
    `M${f(p0[0])} ${f(p0[1])}A${R} ${R} 0 0 1 ${f(p1[0])} ${f(p1[1])}` +
    `L${f(q0[0])} ${f(q0[1])}A${r} ${r} 0 0 0 ${f(q1[0])} ${f(q1[1])}Z`
  );
}

/** The two arcs the quadrant names are set on, both running left to right so text reads upright. */
const halfCircle = (r: number, sweep: 0 | 1) => `M-${r} 0A${r} ${r} 0 0 ${sweep} ${r} 0`;
export const LABEL_ARCS = {
  top: halfCircle(LABEL_RADIUS.top, 1),
  bottom: halfCircle(LABEL_RADIUS.bottom, 0),
} as const;

/** Where each track's name sits: which arc, and how far along it. */
export const LABEL_POSITION: Record<Track, { arc: keyof typeof LABEL_ARCS; offset: string }> = {
  mcpm: { arc: "top", offset: "25%" },
  connected_isv: { arc: "top", offset: "75%" },
  built_on: { arc: "bottom", offset: "25%" },
  delta_sharing: { arc: "bottom", offset: "75%" },
};

export interface RunMark extends EventRun {
  arc: Arc;
  /** The landed-result block, only once results have landed. */
  result: Placement | null;
  /** The amber block in the same place, for a run that stopped in a problem state (#169). */
  halt: Placement | null;
}

export interface StopMark extends EventStop {
  arc: Arc;
  /** The two stopped-action bars, standing just outside the ring that stopped the action. */
  bars: [Placement, Placement];
  /** Where the key letter is drawn. */
  keyAt: Point;
}

/** A judge flag (#169): placed exactly as a ring-3 stop, its bars drawn as outlines. */
export interface FlagMark extends EventFlag {
  arc: Arc;
  bars: [Placement, Placement];
  keyAt: Point;
}

export interface EventLayout {
  runs: RunMark[];
  stops: StopMark[];
  flags: FlagMark[];
}

/** A branch to `layer`, with its two bars and its key's position. */
function branchTo(heading: number, rho: number, layer: RingNumber) {
  const ring = ringRadius(layer);
  const arc = runArc(heading, rho, ring);
  const bar = (y: number, width: number): Placement => ({
    x: ring + 2,
    y,
    width,
    height: 13,
    rotation: arc.endAngle,
  });
  const [kx, ky] = polar(ring + 64, arc.endAngle);
  return {
    arc,
    bars: [bar(-15, 44), bar(2, 27)] as [Placement, Placement],
    keyAt: [kx, ky + 4] as Point,
  };
}

/** Every mark of an event, placed. */
export function layoutEvent(model: EventModel): EventLayout {
  const runs = model.runs.map((run): RunMark => {
    const arc = runArc(run.heading, run.rho, RUN_END_RADIUS);
    const block = { x: RESULT_RADIUS, y: -9, width: 28, height: 18, rotation: arc.endAngle };
    return {
      ...run,
      arc,
      result: run.state === "landed" ? block : null,
      halt: run.state === "stopped" ? block : null,
    };
  });
  const stops = model.stops.map(
    (stop): StopMark => ({ ...stop, ...branchTo(stop.heading, stop.rho, stop.layer) }),
  );
  const flags = (model.flags ?? []).map(
    (flag): FlagMark => ({ ...flag, ...branchTo(flag.heading, flag.rho, 3) }),
  );
  return { runs, stops, flags };
}
