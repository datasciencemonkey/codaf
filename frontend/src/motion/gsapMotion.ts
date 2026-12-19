/**
 * CoDAF motion system — GSAP-orchestrated choreography for an Operate-mode workstation.
 *
 * Rules every recipe in this file follows:
 *   - Tweens touch `transform` and `opacity` only, so they stay on the compositor.
 *   - Content is visible by default. If GSAP never loads (offline chunk, jsdom) or the user
 *     prefers reduced motion, nothing is hidden and nothing moves — state still changes instantly.
 *   - Every tween clears its inline styles when it lands, and every choreography lives in a
 *     `gsap.context()` so an unmount or an interrupting switch reverts it cleanly.
 *   - Routine motion lands inside 180–280ms on `power3.out`; exits are faster than entrances.
 */
import type { gsap as GsapNamespace } from "gsap";

export type Gsap = typeof GsapNamespace;

export const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/** Durations are seconds (GSAP's unit). */
export const MOTION = {
  view: 0.22,
  viewStaggerSpread: 0.06,
  viewStaggerEach: 0.02,
  viewMaxBlocks: 10,
  title: 0.18,
  overlayBackdropIn: 0.14,
  /** Opacity lands first so the panel is legible at once; the spring only carries position. */
  overlayPanelFade: 0.12,
  overlayPanelIn: 0.28,
  overlayOut: 0.13,
  overlayItems: 0.16,
  overlayItemStagger: 0.012,
  overlayMaxItems: 9,
  notice: 0.2,
  indicator: 0.26,
  pulse: 0.45,
  ease: "power3.out",
  easeExit: "power2.in",
  /** A damped spring: one small overshoot, no bounce. */
  spring: "back.out(1.3)",
} as const;

const CLEAR = "opacity,transform";

let runtime: Gsap | null = null;
let pending: Promise<Gsap | null> | null = null;

/** True in a real browser; false in jsdom / SSR, where no motion code should run at all. */
export function hasMotionRuntime(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    typeof window.requestAnimationFrame === "function"
  );
}

export function prefersReducedMotion(): boolean {
  if (!hasMotionRuntime()) return true;
  return window.matchMedia(REDUCED_MOTION_QUERY).matches;
}

/** Fetches the lazy GSAP chunk once. Resolves `null` when motion cannot run here. */
export function loadGsap(): Promise<Gsap | null> {
  if (!hasMotionRuntime()) return Promise.resolve(null);
  if (!pending) {
    pending = import("./gsapRuntime")
      .then((mod) => {
        mod.gsap.config({ nullTargetWarn: false });
        // Until its ticker has dispatched one frame, GSAP defers ("lazy" renders) a tween's
        // from-state to the next tick, so the first reveal after load would show its content at
        // rest for a frame. Whether that frame had already run depended on wall-clock timing.
        // One manual tick makes the first tween render its start at once, like every later one.
        mod.gsap.ticker.tick();
        runtime = mod.gsap;
        return runtime;
      })
      .catch(() => {
        // A failed chunk fetch must never break the workstation: stay static and allow a retry.
        pending = null;
        return null;
      });
  }
  return pending;
}

export function getGsap(): Gsap | null {
  return runtime;
}

/** Motion is on only once GSAP has loaded and the user has not asked for reduced motion. */
export function motionEnabled(): boolean {
  return runtime !== null && !prefersReducedMotion();
}

/* ------------------------------------------------------------------ */
/* Scopes: one live gsap.context() per choreographed region            */
/* ------------------------------------------------------------------ */

export interface MotionScope {
  /**
   * Reverts whatever this scope was still animating, then runs `build` inside a fresh
   * `gsap.context()`. Returns `false` when motion is off so the caller can settle state directly.
   */
  play(build: (gsap: Gsap) => void): boolean;
  /** Kills in-flight tweens and strips every inline style they wrote. */
  dispose(): void;
}

export function createMotionScope(resolveScope: () => Element | null): MotionScope {
  let context: ReturnType<Gsap["context"]> | null = null;
  const dispose = () => {
    context?.revert();
    context = null;
  };
  return {
    play(build) {
      dispose();
      const gsap = runtime;
      const scope = resolveScope();
      if (!gsap || !scope || prefersReducedMotion()) return false;
      context = gsap.context(() => build(gsap), scope);
      return true;
    },
    dispose,
  };
}

/* ------------------------------------------------------------------ */
/* Recipes                                                             */
/* ------------------------------------------------------------------ */

/**
 * View switch: the section card is the same frame in every view, so it stays put while its
 * blocks (header first, then the list) re-stage with a short stagger capped at 80ms in total.
 */
export function revealView(gsap: Gsap, view: Element, title?: Element | null): void {
  const blocks = Array.from(view.children).slice(0, MOTION.viewMaxBlocks);
  if (blocks.length > 0) {
    gsap.fromTo(
      blocks,
      { opacity: 0, y: 8 },
      {
        opacity: 1,
        y: 0,
        duration: MOTION.view,
        ease: MOTION.ease,
        stagger: {
          amount: Math.min(MOTION.viewStaggerSpread, MOTION.viewStaggerEach * (blocks.length - 1)),
        },
        clearProps: CLEAR,
      }
    );
  }
  if (title) {
    gsap.fromTo(
      title,
      { opacity: 0, x: -6 },
      { opacity: 1, x: 0, duration: MOTION.title, ease: MOTION.ease, clearProps: CLEAR }
    );
  }
}

/**
 * Modal reveal: the scrim (which carries the static backdrop blur) fades in while the panel
 * settles with one damped overshoot; its first rows follow as a list.
 */
export function revealOverlay(
  gsap: Gsap,
  backdrop: Element,
  panel: Element,
  items: Element[] = []
): void {
  gsap.fromTo(
    backdrop,
    { opacity: 0 },
    { opacity: 1, duration: MOTION.overlayBackdropIn, ease: "power1.out", clearProps: "opacity" }
  );
  gsap.fromTo(
    panel,
    { opacity: 0 },
    { opacity: 1, duration: MOTION.overlayPanelFade, ease: "power2.out", clearProps: "opacity" }
  );
  gsap.fromTo(
    panel,
    { y: -12, scale: 0.965 },
    {
      y: 0,
      scale: 1,
      duration: MOTION.overlayPanelIn,
      ease: MOTION.spring,
      clearProps: "transform",
    }
  );
  const rows = items.slice(0, MOTION.overlayMaxItems);
  if (rows.length > 0) {
    gsap.fromTo(
      rows,
      { opacity: 0, y: 5 },
      {
        opacity: 1,
        y: 0,
        duration: MOTION.overlayItems,
        ease: MOTION.ease,
        delay: 0.03,
        stagger: MOTION.overlayItemStagger,
        clearProps: CLEAR,
      }
    );
  }
}

/** Modal exit: quicker than the entrance, and it reports back so the overlay can unmount. */
export function dismissOverlay(
  gsap: Gsap,
  backdrop: Element,
  panel: Element,
  onDone: () => void
): void {
  gsap.to(panel, {
    opacity: 0,
    y: -6,
    scale: 0.985,
    duration: MOTION.overlayOut,
    ease: MOTION.easeExit,
  });
  gsap.to(backdrop, {
    opacity: 0,
    duration: MOTION.overlayOut,
    ease: "power1.in",
    onComplete: onDone,
  });
}

/** A notice banner drops in from just above its resting place. */
export function revealNotice(gsap: Gsap, notice: Element): void {
  gsap.fromTo(
    notice,
    { opacity: 0, y: -6 },
    { opacity: 1, y: 0, duration: MOTION.notice, ease: MOTION.ease, clearProps: CLEAR }
  );
}

/** A status dot swells once when its state flips, so the change is seen, not just read. */
export function pulseStatus(gsap: Gsap, dot: Element): void {
  gsap.fromTo(
    dot,
    { scale: 2.4, opacity: 0.45 },
    { scale: 1, opacity: 1, duration: MOTION.pulse, ease: MOTION.ease, clearProps: CLEAR }
  );
}

export interface IndicatorBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Moves the nav's sliding pill onto the active item. Size snaps, position slides (transform
 * only). Works before GSAP has loaded and under reduced motion by placing the pill directly.
 */
export function placeIndicator(pill: HTMLElement, box: IndicatorBox, animate: boolean): void {
  pill.style.width = `${box.width}px`;
  pill.style.height = `${box.height}px`;
  const gsap = runtime;
  if (!gsap) {
    pill.style.transform = `translate3d(${box.x}px, ${box.y}px, 0)`;
    return;
  }
  if (animate && !prefersReducedMotion()) {
    gsap.to(pill, {
      x: box.x,
      y: box.y,
      duration: MOTION.indicator,
      ease: MOTION.ease,
      overwrite: true,
    });
  } else {
    gsap.killTweensOf(pill);
    gsap.set(pill, { x: box.x, y: box.y });
  }
}

export function releaseIndicator(pill: HTMLElement): void {
  runtime?.killTweensOf(pill);
}
