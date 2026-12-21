/**
 * The Cell's geometry (Floorplan spec §4.3, #227): pure numbers on a 100-unit view box centred
 * on 0,0, y down as in SVG, angles in degrees with 0° pointing right. The S1 SVG `CellGlyph` and
 * the WebGL `cellScene` both draw from these values, so the live picture lands on the static one.
 * Same geometry family as Home's detector: the run's line is `runArc`, a circle arc from the core.
 */
import { polar, runArc, type Arc, type Point } from "../home/eventDisplay/geometry";
import type { CellModel } from "./runToCellModel";

export const VIEW = 100;
/** The Sandbox. */
export const CORE = 7;
/** Guardrail rings 1–5, inside out. */
export const RINGS = [13, 19, 25, 31, 37] as const;
/** The outer band: where results land. */
export const BAND = { inner: 41, outer: 47 } as const;
/** The registration ticks at the four quarters, from just outside the band to the box edge. */
export const TICK = { from: BAND.outer + 1.5, to: VIEW / 2 } as const;
/** Progress at the band's inner circle: the farthest the line goes. */
export const MAX_PROGRESS = 6;
/** A landed or stopped block's half-width on the band, in degrees. */
export const BLOCK_SPAN = 7;

const STOPS = [0, ...RINGS, BAND.inner];
const deg = (r: number) => (r * 180) / Math.PI;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/** How far out the line reaches for a progress value (0 the core … 6 the band), linear between. */
export function reachRadius(progress: number): number {
  const p = clamp(progress, 0, MAX_PROGRESS);
  const i = Math.min(MAX_PROGRESS - 1, Math.floor(p));
  return STOPS[i] + (STOPS[i + 1] - STOPS[i]) * (p - i);
}

/** Arc length from the core to radius `r` on a line of curvature radius `rho` (see `runArc`). */
export function lineLength(rho: number, r: number): number {
  const ar = Math.abs(rho);
  return 2 * ar * Math.asin(Math.min(0.999, r / (2 * ar)));
}

/** The point `s` along the line, exactly as `runArc` samples it. */
export function linePoint(heading: number, rho: number, s: number): Point {
  const ar = Math.abs(rho);
  const sign = rho < 0 ? -1 : 1;
  const x = ar * Math.sin(s / ar);
  const y = sign * ar * (1 - Math.cos(s / ar));
  const [c, n] = polar(1, heading);
  return [x * c - y * n, x * n + y * c];
}

/** The angle, seen from the centre, at which the line crosses radius `r`. */
export function lineAngle(heading: number, rho: number, r: number): number {
  return heading + Math.sign(rho) * deg(Math.asin(Math.min(0.999, r / (2 * Math.abs(rho)))));
}

const f = (n: number) => n.toFixed(2);

/** An arc of the circle of radius `r`, `span` degrees either side of `angle`, as SVG path data. */
export function ringArc(r: number, angle: number, span: number): string {
  const [x1, y1] = polar(r, angle - span);
  const [x2, y2] = polar(r, angle + span);
  return `M${f(x1)} ${f(y1)}A${r} ${r} 0 0 1 ${f(x2)} ${f(y2)}`;
}

/** The band between the outer circles, `span` degrees either side of `angle`: a block. */
export function bandBlock(angle: number, span: number): string {
  const { inner, outer } = BAND;
  const [a, b, c, d] = [polar(inner, angle - span), polar(outer, angle - span), polar(outer, angle + span), polar(inner, angle + span)];
  return `M${f(a[0])} ${f(a[1])}L${f(b[0])} ${f(b[1])}A${outer} ${outer} 0 0 1 ${f(c[0])} ${f(c[1])}L${f(d[0])} ${f(d[1])}A${inner} ${inner} 0 0 0 ${f(a[0])} ${f(a[1])}Z`;
}

export type GuardPart = "hook" | "judge-blocked" | "judge-flagged";

/** A guardrail mark: an arc of a ring centred where the line crosses it. */
export interface GuardMark {
  part: GuardPart;
  radius: number;
  angle: number;
  /** Half-width in degrees. */
  span: number;
  /** Stroke width in CSS px: 3 for a bar (blocked), 1 for an outline (flagged, let through). */
  weight: number;
  /** The ring the mark stands for, whose crossing places it. */
  ring: 2 | 3;
}

export interface CellLayout {
  /** The line's radius reached. */
  reach: number;
  /** The drawn line, from the core to `reach`; null while queued. */
  path: Arc | null;
  guards: GuardMark[];
  block: { part: "landed" | "stopped"; angle: number; span: number } | null;
}

/** Every mark of a Cell, placed. */
export function layoutCell(model: CellModel, steps = 32): CellLayout {
  const { heading, rho } = model;
  const reach = reachRadius(model.progress);
  const path = reach > 0 ? runArc(heading, rho, reach, steps) : null;
  const at = (ring: 2 | 3) => lineAngle(heading, rho, RINGS[ring - 1]);
  const guards: GuardMark[] = [
    ...(model.guards.hook ? [{ part: "hook" as const, radius: RINGS[1], angle: at(2), span: 14, weight: 3, ring: 2 as const }] : []),
    ...(model.guards.judgeBlocked
      ? [{ part: "judge-blocked" as const, radius: RINGS[2], angle: at(3), span: 12, weight: 3, ring: 3 as const }]
      : []),
    ...(model.guards.judgeFlagged
      ? [{ part: "judge-flagged" as const, radius: RINGS[2] + 2.5, angle: at(3), span: 18, weight: 1, ring: 3 as const }]
      : []),
  ];
  const block = model.block ? { part: model.block, angle: path ? path.endAngle : heading, span: BLOCK_SPAN } : null;
  return { reach, path, guards, block };
}
