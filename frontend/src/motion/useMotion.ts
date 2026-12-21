/**
 * React bindings for the CoDAF motion system. Each hook owns one `MotionScope`
 * (a `gsap.context()`), reverts it on unmount, and degrades to an instant state change whenever
 * motion is unavailable — so components never branch on "is GSAP here yet?".
 */
import {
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
  revealOverlay,
  type MotionScope,
} from "./gsapMotion";

export function useMotionScope(scopeRef: RefObject<Element | null>): MotionScope {
  const scope = useMemo(() => createMotionScope(() => scopeRef.current), [scopeRef]);
  useEffect(() => () => scope.dispose(), [scope]);
  return scope;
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
