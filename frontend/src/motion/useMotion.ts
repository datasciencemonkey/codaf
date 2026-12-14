/**
 * React bindings for the CoDAF motion system. Each hook owns one `MotionScope`
 * (a `gsap.context()`), reverts it on unmount, and degrades to an instant state change whenever
 * motion is unavailable — so components never branch on "is GSAP here yet?".
 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import {
  createMotionScope,
  dismissOverlay,
  motionEnabled,
  placeIndicator,
  pulseStatus,
  releaseIndicator,
  revealNotice,
  revealOverlay,
  revealView,
  type IndicatorBox,
  type MotionScope,
} from "./gsapMotion";

export function useMotionScope(scopeRef: RefObject<Element | null>): MotionScope {
  const scope = useMemo(() => createMotionScope(() => scopeRef.current), [scopeRef]);
  useEffect(() => () => scope.dispose(), [scope]);
  return scope;
}

/**
 * Re-stages the active view whenever `viewKey` changes. Deliberately silent on first paint:
 * the workstation loads straight into the task, with no page-load choreography.
 */
export function useViewReveal(
  containerRef: RefObject<HTMLElement | null>,
  viewKey: string,
  titleRef?: RefObject<HTMLElement | null>
): void {
  const scope = useMotionScope(containerRef);
  const shownKey = useRef(viewKey);

  useLayoutEffect(() => {
    if (shownKey.current === viewKey) return;
    shownKey.current = viewKey;
    const view = containerRef.current?.querySelector(":scope > section.codaf-section");
    if (!view) return;
    scope.play((gsap) => revealView(gsap, view, titleRef?.current ?? null));
  }, [viewKey, containerRef, titleRef, scope]);
}

/**
 * Keeps the nav's sliding pill on the active item. The pill only takes over the active styling
 * (`data-indicator="ready"`) once it has real layout to measure, so unmeasured environments keep
 * the plain CSS active state.
 */
export function useNavIndicator(
  navRef: RefObject<HTMLElement | null>,
  pillRef: RefObject<HTMLElement | null>,
  activeKey: string
): void {
  const seated = useRef<IndicatorBox | null>(null);

  const place = useCallback(
    (animate: boolean) => {
      const nav = navRef.current;
      const pill = pillRef.current;
      if (!nav || !pill) return;
      const active = nav.querySelector<HTMLElement>(".codaf-nav-btn.is-active");
      const rect = active?.getBoundingClientRect();
      if (!rect || rect.width === 0) {
        nav.removeAttribute("data-indicator");
        seated.current = null;
        return;
      }
      // Client rects, not offsetTop/offsetWidth: those round to whole px and nav rows are
      // fractional (34.25px), which left the pill up to half a pixel off its item.
      const origin = nav.getBoundingClientRect();
      const box: IndicatorBox = {
        x: rect.left - origin.left - nav.clientLeft + nav.scrollLeft,
        y: rect.top - origin.top - nav.clientTop + nav.scrollTop,
        width: rect.width,
        height: rect.height,
      };
      const prev = seated.current;
      const same = (a: number, b: number) => Math.abs(a - b) < 0.01;
      if (
        prev &&
        same(prev.x, box.x) &&
        same(prev.y, box.y) &&
        same(prev.width, box.width) &&
        same(prev.height, box.height)
      ) {
        return;
      }
      // The very first placement just appears; after that, a change of view slides
      placeIndicator(pill, box, animate && prev !== null);
      seated.current = box;
      nav.setAttribute("data-indicator", "ready");
    },
    [navRef, pillRef]
  );

  useLayoutEffect(() => {
    place(true);
  }, [activeKey, place]);

  // Reflow (responsive wrap, a count badge appearing, late font metrics) re-seats the pill
  // without sliding it. `place` ignores reports that leave the active item where it was, which
  // includes the report every ResizeObserver delivers on observe().
  useEffect(() => {
    const nav = navRef.current;
    const pill = pillRef.current;
    if (!nav || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => place(false));
    observer.observe(nav);
    nav.querySelectorAll(".codaf-nav-btn").forEach((item) => observer.observe(item));
    return () => {
      observer.disconnect();
      if (pill) releaseIndicator(pill);
    };
  }, [navRef, pillRef, place]);
}

/** Pulses a status dot once each time `value` changes after the first render. */
export function useStatusPulse(dotRef: RefObject<HTMLElement | null>, value: string): void {
  const scope = useMotionScope(dotRef);
  const shown = useRef(value);

  useLayoutEffect(() => {
    if (shown.current === value) return;
    shown.current = value;
    const dot = dotRef.current;
    if (dot) scope.play((gsap) => pulseStatus(gsap, dot));
  }, [value, dotRef, scope]);
}

/** Drops an element in once, when it mounts (notice banners). */
export function useEnterReveal(ref: RefObject<HTMLElement | null>): void {
  const scope = useMotionScope(ref);

  useLayoutEffect(() => {
    const el = ref.current;
    if (el) scope.play((gsap) => revealNotice(gsap, el));
  }, [ref, scope]);
}

export interface OverlayPresence<B extends HTMLElement, P extends HTMLElement> {
  /** Render the overlay while this is true — it outlives `open` by the exit tween. */
  present: boolean;
  backdropRef: RefObject<B | null>;
  panelRef: RefObject<P | null>;
}

/**
 * Presence for modal overlays: mounts in the same render that `open` flips on, plays the
 * spring/blur reveal, and holds the DOM just long enough to play the exit. With motion off,
 * `present` simply mirrors `open`, so behaviour is identical to a plain conditional render.
 */
export function useOverlayPresence<
  B extends HTMLElement = HTMLDivElement,
  P extends HTMLElement = HTMLDivElement,
>(open: boolean, itemSelector?: string): OverlayPresence<B, P> {
  const [present, setPresent] = useState(open);
  const backdropRef = useRef<B | null>(null);
  const panelRef = useRef<P | null>(null);
  const scope = useMotionScope(backdropRef);

  // Derived state, settled during render so the overlay never lags a frame behind `open`
  if (open && !present) setPresent(true);
  if (!open && present && !motionEnabled()) setPresent(false);

  useLayoutEffect(() => {
    const backdrop = backdropRef.current;
    const panel = panelRef.current;
    if (!backdrop || !panel) return;

    if (open) {
      backdrop.style.pointerEvents = "";
      const items = itemSelector ? Array.from(panel.querySelectorAll(itemSelector)) : [];
      scope.play((gsap) => revealOverlay(gsap, backdrop, panel, items));
      return;
    }

    // Closing: release the pointer immediately so the UI underneath is usable during the exit
    backdrop.style.pointerEvents = "none";
    const leaving = scope.play((gsap) =>
      dismissOverlay(gsap, backdrop, panel, () => setPresent(false))
    );
    if (!leaving) setPresent(false);
  }, [open, present, itemSelector, scope]);

  return { present, backdropRef, panelRef };
}
