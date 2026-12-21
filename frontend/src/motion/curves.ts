/**
 * The one clock and the two curves (Floorplan spec §4.1 #3, §5.4), shared by the Floor's motion
 * (`floorMotion.ts`) and Home's. Kept apart so Home, in the entry chunk, never pulls the Floor's
 * motion pass in with it.
 */
export const BEAT_MS = 70;

/** `--dur-1` … `--dur-4`, in seconds (GSAP's unit): 2, 4, 6 and 10 beats. */
export const DUR = { 1: 0.14, 2: 0.28, 3: 0.42, 4: 0.7 } as const;

/** CSS's cubic-bezier(x1, y1, x2, y2) as an easing function of progress, for GSAP. */
export function cubicBezier(x1: number, y1: number, x2: number, y2: number): (x: number) => number {
  const at = (a: number, b: number, t: number) => 3 * (1 - t) ** 2 * t * a + 3 * (1 - t) * t * t * b + t ** 3;
  return (x) => {
    if (x <= 0 || x >= 1) return x <= 0 ? 0 : 1;
    // x(t) is monotonic for 0 ≤ x1, x2 ≤ 1: bisect it
    let lo = 0;
    let hi = 1;
    for (let i = 0; i < 30; i++) {
      const t = (lo + hi) / 2;
      if (at(x1, x2, t) < x) lo = t;
      else hi = t;
    }
    return at(y1, y2, (lo + hi) / 2);
  };
}

/** The one curve, `--ease-out`. */
export const EASE_OUT = cubicBezier(0.16, 1, 0.3, 1);
/** `--ease-snap`: one small overshoot, for approve and ship only. */
export const EASE_SNAP = cubicBezier(0.34, 1.4, 0.64, 1);
