/**
 * Home and Launch motion (design spec §9), on the workstation's GSAP runtime
 * (`motion/gsapMotion.ts`: lazy `loadGsap()`, one `gsap.context()` per region).
 *
 * One clock: every timed value is a number of `--pf-beat` (70 ms) or a duration the spec names,
 * on one curve, `cubic-bezier(0.16, 1, 0.3, 1)`. Under reduced motion nothing here moves: the
 * collision shows its finished picture, the vertex ring does not expand and Home switches to
 * Launch at once. Colour and opacity feedback that confirms an action stays (home.css).
 *
 * What runs where:
 * - The collision (once per session, on Home's first paint) is a GSAP timeline. It draws the
 *   SVG's runs on with a dash offset and fades their blocks in with `fill-opacity`, and writes
 *   each mark's progress to `data-draw` / `data-land`, which `EventDisplay` mirrors into the
 *   WebGL scene (whose canvas is what shows once it has taken over).
 * - The vertex ring expansion and the sign-in ring flash are CSS animations of pseudo-elements
 *   and ring strokes (GSAP cannot reach a pseudo-element); this module only starts them.
 * - Home → Launch is a view transition where the browser has one.
 */
import { useEffect, useLayoutEffect, useState, type RefObject } from "react";
import {
  hasMotionRuntime,
  loadGsap,
  prefersReducedMotion,
  type Gsap,
} from "../motion/gsapMotion";
import { useMotionScope } from "../motion/useMotion";
import { OUTER_BAND } from "./eventDisplay/geometry";

export const BEAT_MS = 70;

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

/** The one curve (`--pf-ease` in home.css). */
export const PF_EASE = cubicBezier(0.16, 1, 0.3, 1);

/* ------------------------------------------------------------------ */
/* The collision: runs draw outward, then their results land          */
/* ------------------------------------------------------------------ */

/** Seconds (GSAP's unit), from §9's table. */
export const COLLISION = {
  /** Rings, labels and copy are already up; the first run starts here. */
  start: 0.25,
  stagger: BEAT_MS / 1000,
  draw: 0.9,
  /** A result block or the amber bars appear this long after their run starts… */
  landAfter: 1,
  /** …in this long, with no movement. */
  land: 0.25,
} as const;

const PLAYED_KEY = "pf-collision-played";
/** If GSAP has not arrived by then, show the finished picture and skip the sequence. */
const GSAP_DEADLINE_MS = 1500;

function collisionPlayed(): boolean {
  try {
    return window.sessionStorage.getItem(PLAYED_KEY) !== null;
  } catch {
    return false;
  }
}

function markCollisionPlayed(): void {
  try {
    window.sessionStorage.setItem(PLAYED_KEY, "1");
  } catch {
    // Storage unavailable: it may play again on the next visit, which is harmless
  }
}

const lengths = new WeakMap<SVGPathElement, number>();

function pathLength(path: SVGPathElement): number {
  let length = lengths.get(path);
  if (length === undefined) {
    length = typeof path.getTotalLength === "function" ? path.getTotalLength() : 0;
    lengths.set(path, length);
  }
  return length;
}

const round = (n: number) => String(Math.round(n * 1e4) / 1e4);

/**
 * One frame of a mark group: its run line drawn to `line` (0–1) and its result block or amber
 * bars at `block` opacity. `fill-opacity`, not `opacity`, so Home's hover isolation (which fades
 * the children's `opacity`) still works mid-sequence.
 */
function paintMark(group: SVGGElement, line: number, block: number): void {
  group.dataset.draw = round(line);
  group.dataset.land = round(block);
  const path = group.querySelector<SVGPathElement>(".pf-det-run");
  const length = path ? pathLength(path) : 0;
  if (path?.classList.contains("pf-det-run-drafted")) {
    // A drafted run keeps its own dashes, so it fades in rather than drawing on
    path.style.strokeOpacity = round(line);
  } else if (path && length > 0) {
    // A gap of twice the length keeps the next dash off the path; +1 hides the round start cap
    path.style.strokeDasharray = `${round(length)} ${round(2 * length)}`;
    path.style.strokeDashoffset = round((length + 1) * (1 - line));
  }
  for (const el of group.querySelectorAll<SVGElement>(".pf-det-hit, .pf-det-dep")) {
    el.style.fillOpacity = round(block);
  }
}

function clearMark(group: SVGGElement): void {
  delete group.dataset.draw;
  delete group.dataset.land;
  for (const el of group.querySelectorAll<SVGElement>(".pf-det-run, .pf-det-hit, .pf-det-dep")) {
    el.style.removeProperty("stroke-dasharray");
    el.style.removeProperty("stroke-dashoffset");
    el.style.removeProperty("stroke-opacity");
    el.style.removeProperty("fill-opacity");
    if (el.getAttribute("style") === "") el.removeAttribute("style");
  }
}

/** The §9 timeline over the mark groups, in model order (runs, then stopped actions). */
export function collisionTimeline(gsap: Gsap, groups: SVGGElement[]): ReturnType<Gsap["timeline"]> {
  const state = groups.map(() => ({ line: 0, block: 0 }));
  const tl = gsap.timeline({
    onUpdate: () => groups.forEach((g, i) => paintMark(g, state[i].line, state[i].block)),
  });
  state.forEach((mark, i) => {
    const start = COLLISION.start + i * COLLISION.stagger;
    tl.to(mark, { line: 1, duration: COLLISION.draw, ease: PF_EASE }, start);
    tl.to(mark, { block: 1, duration: COLLISION.land, ease: "none" }, start + COLLISION.landAfter);
  });
  return tl;
}

const motionAllowed = () => hasMotionRuntime() && !prefersReducedMotion();

/**
 * Home's focal sequence: plays once per session, from the first paint. The runs are hidden in a
 * layout effect (before that paint) and drawn when GSAP arrives; if it fails, has not arrived
 * within 1.5 s, or motion is off, the finished picture is shown. `data-collision="playing"` sits on the root meanwhile.
 * It also starts loading GSAP for the rest of Home and Launch's motion.
 */
export function useCollision(rootRef: RefObject<HTMLElement | null>): void {
  // Decided once per mount, so StrictMode's effect replay plays the same sequence again
  const [play] = useState(() => motionAllowed() && !collisionPlayed());
  const scope = useMotionScope(rootRef);

  useEffect(() => {
    if (motionAllowed()) void loadGsap();
  }, []);

  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!play || !root) return;
    const groups = [...root.querySelectorAll<SVGGElement>("svg.pf-det [data-mark]")];
    if (groups.length === 0) return;
    markCollisionPlayed();
    const mounted = performance.now();
    let live = true;
    const settle = () => {
      groups.forEach(clearMark);
      delete root.dataset.collision;
    };
    groups.forEach((g) => paintMark(g, 0, 0));
    root.dataset.collision = "playing";

    // A chunk that never arrives (a stalled request) must not leave the runs hidden
    const deadline = window.setTimeout(() => {
      live = false;
      settle();
    }, GSAP_DEADLINE_MS);
    void loadGsap().then(() => {
      if (!live) return;
      window.clearTimeout(deadline);
      const playing = scope.play((gsap) => {
        // A new timeline starts at GSAP's global time, which only moves on a tick. After a long
        // task (the WebGL scene compiling its shaders) that time is stale, and the next tick would
        // jump every run forward by the gap. Bring the clock up to now first.
        gsap.ticker.tick();
        const tl = collisionTimeline(gsap, groups);
        tl.eventCallback("onComplete", settle);
        // The clock starts at first paint: if GSAP took a while, start the first run at once
        tl.time(Math.min((performance.now() - mounted) / 1000, COLLISION.start));
      });
      if (!playing) settle();
    });
    return () => {
      live = false;
      window.clearTimeout(deadline);
      scope.dispose();
      settle();
    };
  }, [play, rootRef, scope]);
}

/* ------------------------------------------------------------------ */
/* The vertex: ring expansion on press                                 */
/* ------------------------------------------------------------------ */

export const FIRE_MS = 6 * BEAT_MS;

/**
 * The vertex's outer ring expands to the run folder's outer radius (392 in the drawing's units)
 * and fades (home.css `[data-fire]`). Returns how long it plays: 0 under reduced motion, where
 * the press acts at once.
 */
export function fireVertex(beam: HTMLElement | null, detector: Element | null): number {
  if (!beam || !motionAllowed()) return 0;
  const width = detector?.getBoundingClientRect().width || 820;
  beam.style.setProperty("--pf-fire-r", `${((width * OUTER_BAND.outer) / 820).toFixed(1)}px`);
  // Restart the animation if it is still running
  beam.removeAttribute("data-fire");
  void beam.offsetWidth;
  beam.setAttribute("data-fire", "");
  window.setTimeout(() => {
    beam.removeAttribute("data-fire");
    beam.style.removeProperty("--pf-fire-r");
  }, FIRE_MS);
  return FIRE_MS;
}

/* ------------------------------------------------------------------ */
/* Home → Launch                                                       */
/* ------------------------------------------------------------------ */

/** How Launch arrives: inside a view transition, or with its copy fading in (no transition). */
export type Arrival = "view-transition" | "fade";

let arrival: Arrival | null = null;

/** Launch reads how it arrived without taking it (safe in a state initializer). */
export function peekArrival(): Arrival | null {
  return arrival;
}

export function clearArrival(): void {
  arrival = null;
}

/** Desktop only: on the phone the stage is a column and Home and Launch stack differently. */
const DESKTOP_QUERY = "(min-width: 901px)";

/**
 * Home's vertex press (§9): the detector, the field, the vertex and the chips stay where they
 * are while the copy cross-fades to Launch's. With `document.startViewTransition` (and the stage
 * at the top of the page, so nothing has to move), the browser cross-fades the two pages; Launch
 * then expands its vertex ring. Without it, Launch fades its copy in. `go` switches the page.
 */
export function launchFromHome(go: () => void, fromStage: boolean): void {
  if (!motionAllowed()) {
    arrival = null;
    go();
    return;
  }
  const transition =
    fromStage &&
    typeof document.startViewTransition === "function" &&
    window.scrollY < 1 &&
    window.matchMedia(DESKTOP_QUERY).matches;
  arrival = transition ? "view-transition" : "fade";
  if (!transition) {
    go();
    return;
  }
  document.startViewTransition(
    () =>
      new Promise<void>((resolve) => {
        // The hash change is a task; Root re-renders on it, then the new page is captured
        const done = () => {
          window.removeEventListener("hashchange", done);
          window.clearTimeout(timer);
          window.setTimeout(resolve, 0);
        };
        const timer = window.setTimeout(done, 300);
        window.addEventListener("hashchange", done);
        go();
      }),
  );
}

/* ------------------------------------------------------------------ */
/* Launch: sign-in flash timing; Home: the guardrail rows             */
/* ------------------------------------------------------------------ */

/**
 * How long Launch's stage carries `data-flash="signin"`: the step circle fills and rings 1–5
 * flash one beat apart, then settle (home.css).
 */
export const SIGNIN_FLASH_MS = 5 * BEAT_MS + 300;

/**
 * Calls `onActive` with the index of the row crossing the middle of the viewport, or null when
 * none does (§6.3: the guardrails section's only scroll-linked effect).
 */
export function watchMiddleRow(
  rows: Element[],
  onActive: (index: number | null) => void,
): () => void {
  if (typeof IntersectionObserver === "undefined" || rows.length === 0) return () => undefined;
  const crossing = new Set<number>();
  // A zero-height root at the middle line: a row intersects it while it spans the line
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const i = rows.indexOf(entry.target);
        if (entry.isIntersecting) crossing.add(i);
        else crossing.delete(i);
      }
      onActive(crossing.size > 0 ? Math.max(...crossing) : null);
    },
    { rootMargin: "-50% 0px -50% 0px" },
  );
  rows.forEach((row) => observer.observe(row));
  return () => observer.disconnect();
}
