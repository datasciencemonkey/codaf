import {
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
} from "react";
import { DUR, EASE_OUT } from "../motion/curves";
import type { MotionScope } from "../motion/gsapMotion";
import {
  moveBy,
  nudge,
  offsetsOf,
  parseSpot,
  serializeSpot,
  spotOf,
  SPOT_KEY,
  type Offsets,
  type Room,
  type Size,
  type Spot,
} from "./composerSpot";

/** The top bar's height (`--bar-h`): the pill keeps a margin under it. */
const BAR_PX = 56;
/** A press that moves less than this is a click, not a drag. */
const DRAG_SLOP_PX = 4;
/** Controls a drag never starts on (the grip is part of the frame). */
const CONTROLS = "textarea, input, a, button:not(.fp-agent-grip)";

/** The pill's frame: the pill less its field and its buttons. */
export const pillFrame = (target: Element) => target.closest(`${CONTROLS}, .fp-composer`) === null;
/** The open panel's frame: its header less its buttons (#291). */
export const headFrame = (target: Element) => target.closest(".fp-agent-head") !== null && target.closest(CONTROLS) === null;

function storedSpot(key: string): Spot | null {
  try {
    return parseSpot(window.localStorage.getItem(key));
  } catch {
    return null;
  }
}

function keepSpot(key: string, spot: Spot | null) {
  try {
    if (spot) window.localStorage.setItem(key, serializeSpot(spot));
    else window.localStorage.removeItem(key);
  } catch {
    // Storage unavailable: it stays where it is for this visit
  }
}

/** The layout viewport a fixed element is placed in (without the scrollbar). */
function viewportNow(): Size {
  const root = document.documentElement;
  return { width: root.clientWidth || window.innerWidth, height: root.clientHeight || window.innerHeight };
}

export interface ComposerSpot {
  /** Inline `right` (and `bottom`) once moved; none in the corner, where the sheet puts it. */
  style: CSSProperties | undefined;
  /** The owner moved it (so "Reset position" shows). */
  moved: boolean;
  /** A drag is under way. */
  moving: boolean;
  /** On the panel: a drag by the frame, and a double-click on it to reset. */
  frame: {
    onPointerDown(e: ReactPointerEvent<HTMLElement>): void;
    onDoubleClick(e: ReactMouseEvent<HTMLElement>): void;
  };
  gripRef: RefObject<HTMLButtonElement | null>;
  /** The grip's arrow keys (Shift: bigger steps). */
  onGripKeyDown(e: ReactKeyboardEvent<HTMLButtonElement>): void;
  /** "Reset position": back to the corner, focus on the grip. */
  reset(): void;
}

/**
 * The floating pill (#265) and the open panel (dock and wide, #291): where the owner moved it,
 * kept per browser (`storageKey`), clamped to the window as it resizes. Only while `enabled`
 * (not on a phone); otherwise the sheet places it. The open panel moves sideways only (`lockY`)
 * and is dragged by its header (`isFrame`). Resets and arrow steps glide on the one curve
 * (`scope.play`, so never under reduced motion); a drag follows the pointer.
 */
export function useComposerSpot({
  panelRef,
  enabled,
  margin,
  scope,
  storageKey = SPOT_KEY,
  isFrame = pillFrame,
  lockY = false,
}: {
  panelRef: RefObject<HTMLElement | null>;
  enabled: boolean;
  margin: number;
  scope: MotionScope;
  storageKey?: string;
  isFrame?: (target: Element) => boolean;
  lockY?: boolean;
}): ComposerSpot {
  const [spot, setSpot] = useState<Spot | null>(() => storedSpot(storageKey));
  const [drag, setDrag] = useState<Offsets | null>(null);
  const [viewport, setViewport] = useState<Size>(viewportNow);
  const [box, setBox] = useState<Size>({ width: 0, height: 0 });
  const gripRef = useRef<HTMLButtonElement | null>(null);
  const glideFrom = useRef<{ rect: DOMRect; seconds: number } | null>(null);

  // The window and its own box, before the first frame it floats in. The page's box changes
  // when a scrollbar comes or goes (no resize event); the preview line and the field change its
  useLayoutEffect(() => {
    const el = panelRef.current;
    if (!enabled || !el) return;
    const measure = () => {
      setViewport((v) => {
        const now = viewportNow();
        return v.width === now.width && v.height === now.height ? v : now;
      });
      setBox((b) => (b.width === el.offsetWidth && b.height === el.offsetHeight ? b : { width: el.offsetWidth, height: el.offsetHeight }));
    };
    measure();
    window.addEventListener("resize", measure);
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    observer?.observe(el);
    observer?.observe(document.documentElement);
    return () => {
      window.removeEventListener("resize", measure);
      observer?.disconnect();
    };
  }, [enabled, panelRef]);

  const room: Room = { viewport, box, margin, bar: BAR_PX, lockY };
  const roomRef = useRef(room);
  roomRef.current = room;
  const offsets = drag ?? offsetsOf(spot, room);
  const offsetsRef = useRef(offsets);
  offsetsRef.current = offsets;

  // A reset or an arrow step glides from where the pill was (translation only)
  useLayoutEffect(() => {
    const from = glideFrom.current;
    const el = panelRef.current;
    glideFrom.current = null;
    if (!from || !el) return;
    scope.play((gsap) => {
      const to = el.getBoundingClientRect();
      const x = from.rect.left - to.left;
      const y = from.rect.top - to.top;
      if (x || y) gsap.from(el, { x, y, duration: from.seconds, ease: EASE_OUT, clearProps: "transform" });
    });
  });

  const place = useCallback(
    (next: Offsets | null, glide: number | null) => {
      const el = panelRef.current;
      if (glide !== null && el) glideFrom.current = { rect: el.getBoundingClientRect(), seconds: glide };
      const kept = next ? spotOf(next, roomRef.current) : null;
      setSpot(kept);
      keepSpot(storageKey, kept);
    },
    [panelRef, storageKey]
  );

  const reset = useCallback(() => {
    place(null, DUR[3]);
    gripRef.current?.focus();
  }, [place]);

  const onPointerDown = (e: ReactPointerEvent<HTMLElement>) => {
    if (!enabled || e.button !== 0 || !(e.target instanceof Element) || !isFrame(e.target)) return;
    e.preventDefault();
    const el = e.currentTarget;
    const start = offsetsRef.current;
    const [sx, sy] = [e.clientX, e.clientY];
    let last: Offsets | null = null;
    let done = false;
    el.setPointerCapture?.(e.pointerId);
    const move = (ev: PointerEvent) => {
      const [dx, dy] = [ev.clientX - sx, ev.clientY - sy];
      if (!last && Math.hypot(dx, dy) < DRAG_SLOP_PX) return;
      last = moveBy(start, dx, dy, roomRef.current);
      setDrag(last);
    };
    // Dropped, or a touch the system took over: it stays where it was let go
    const stop = () => {
      if (done) return;
      done = true;
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", stop);
      el.removeEventListener("pointercancel", stop);
      el.removeEventListener("lostpointercapture", stop);
      setDrag(null);
      if (last) place(last, null);
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", stop);
    el.addEventListener("pointercancel", stop);
    el.addEventListener("lostpointercapture", stop);
  };

  // The press's pointer capture retargets the double-click to the panel itself, so ask what is
  // under the pointer (jsdom has no `elementFromPoint`: its target is the real one)
  const onDoubleClick = (e: ReactMouseEvent<HTMLElement>) => {
    const at = typeof document.elementFromPoint === "function" ? (document.elementFromPoint(e.clientX, e.clientY) ?? e.target) : e.target;
    if (!enabled || !(at instanceof Element) || !e.currentTarget.contains(at) || !isFrame(at) || spot === null) return;
    place(null, DUR[3]);
  };

  const onGripKeyDown = (e: ReactKeyboardEvent<HTMLButtonElement>) => {
    const next = nudge(offsetsRef.current, e.key, e.shiftKey, roomRef.current);
    if (!next) return;
    e.preventDefault();
    const now = offsetsRef.current;
    if (next.right !== now.right || next.bottom !== now.bottom) place(next, DUR[1]);
  };

  const placed = enabled && (drag !== null || spot !== null);
  return {
    // Sideways only: the sheet keeps its top and bottom
    style: placed ? (lockY ? { right: `${offsets.right}px` } : { right: `${offsets.right}px`, bottom: `${offsets.bottom}px` }) : undefined,
    moved: enabled && spot !== null,
    moving: enabled && drag !== null,
    frame: { onPointerDown, onDoubleClick },
    gripRef,
    onGripKeyDown,
    reset,
  };
}
