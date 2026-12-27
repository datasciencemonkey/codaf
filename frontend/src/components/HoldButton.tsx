import {
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
} from "react";
import { REDUCED_MOTION_QUERY } from "../motion/gsapMotion";

/**
 * Hold to allow (Floorplan spec §2.8, §4.2 #9, #212): the one decision that lets a guarded
 * command through is made deliberate by a 600 ms hold while an SVG ring closes round the
 * button. Every other way of pressing it (keyboard, assistive tech, a quick click, reduced
 * motion) gets two steps in place instead: the first press arms "Confirm allow", the second
 * confirms. Hold is never the only path.
 *
 * - The ring is drawn by CSS from `data-holding`, so it moves only while a pointer is down.
 * - A double click never confirms (its second click has `detail` 2), and an auto-repeated
 *   Enter is not a second press.
 * - Escape, leaving the button (blur) or pressing anywhere else steps back from "Confirm".
 * - The parent keys this button by what it allows, so a hold or an armed step on one text
 *   can never confirm a different one.
 */
export interface HoldButtonProps {
  /** The hold label, e.g. "Hold to allow". */
  label: string;
  /** The first step's label under reduced motion, e.g. "Allow". */
  stepLabel: string;
  /** The armed second step, e.g. "Confirm allow". */
  confirmLabel: string;
  onConfirm: () => void;
  /** The hold, in ms (spec: 600). */
  ms?: number;
  disabled?: boolean;
  /** Shown while the decision is being sent, e.g. "Allowing…". */
  busyLabel?: string;
  busy?: boolean;
  /** The id of the text that says what the decision does (`aria-describedby`). */
  describedBy?: string;
}

function subscribeReduced(onChange: () => void) {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(REDUCED_MOTION_QUERY);
  query.addEventListener?.("change", onChange);
  return () => query.removeEventListener?.("change", onChange);
}

const readReduced = () =>
  typeof window.matchMedia === "function" && window.matchMedia(REDUCED_MOTION_QUERY).matches;

/** `prefers-reduced-motion`, live. Without `matchMedia` there is no motion setting to honour. */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribeReduced, readReduced, () => false);
}

export function HoldButton({
  label,
  stepLabel,
  confirmLabel,
  onConfirm,
  ms = 600,
  disabled = false,
  busyLabel,
  busy = false,
  describedBy,
}: HoldButtonProps) {
  const reduced = useReducedMotion();
  const [holding, setHolding] = useState(false);
  const [armed, setArmed] = useState(false);
  const timer = useRef<number | null>(null);
  // The click that ends a completed hold belongs to that hold
  const heldThrough = useRef(false);
  const ref = useRef<HTMLButtonElement>(null);
  const inactive = disabled || busy;

  const stopTimer = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
  };
  useEffect(() => stopTimer, []);

  // Turned off mid-hold (busy, or another decision on the card): the hold and the step end
  useEffect(() => {
    if (!inactive) return;
    stopTimer();
    setHolding(false);
    setArmed(false);
  }, [inactive]);

  // An armed step steps back when the owner presses anywhere else (Safari never blurs a button)
  useEffect(() => {
    if (!armed) return;
    const away = (e: Event) => {
      if (!ref.current?.contains(e.target as Node)) setArmed(false);
    };
    document.addEventListener("pointerdown", away, true);
    return () => document.removeEventListener("pointerdown", away, true);
  }, [armed]);

  const confirm = () => {
    setArmed(false);
    onConfirm();
  };

  const release = () => {
    if (timer.current === null) return;
    stopTimer();
    setHolding(false);
  };

  const onPointerDown = (e: PointerEvent<HTMLButtonElement>) => {
    if (reduced || inactive || armed || (e.button !== undefined && e.button !== 0)) return;
    heldThrough.current = false;
    setHolding(true);
    stopTimer();
    timer.current = window.setTimeout(() => {
      timer.current = null;
      heldThrough.current = true;
      // The click right after the pointer comes up is swallowed. It is waited for on the window:
      // a decision that is refused at once has turned the button off and on again by then (#379)
      const up = () => {
        window.removeEventListener("pointerup", up, true);
        window.removeEventListener("pointercancel", up, true);
        window.setTimeout(() => (heldThrough.current = false), 0);
      };
      window.addEventListener("pointerup", up, true);
      window.addEventListener("pointercancel", up, true);
      setHolding(false);
      confirm();
    }, ms);
  };

  const onClick = (e: MouseEvent<HTMLButtonElement>) => {
    if (heldThrough.current) {
      heldThrough.current = false;
      return;
    }
    if (inactive) return;
    if (!armed) {
      setArmed(true);
      return;
    }
    // The second click of a double click is not a deliberate second step
    if (e.detail >= 2) return;
    confirm();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.repeat && (e.key === "Enter" || e.key === " ")) e.preventDefault();
    else if (e.key === "Escape" && armed) {
      e.stopPropagation();
      setArmed(false);
    }
  };

  const text = busy && busyLabel ? busyLabel : armed ? confirmLabel : reduced ? stepLabel : label;
  return (
    <span className="fp-hold-wrap">
      <button
        ref={ref}
        type="button"
        className="fp-hold"
        data-mode={reduced ? "two-step" : "hold"}
        data-holding={holding ? "true" : "false"}
        data-armed={armed ? "true" : "false"}
        disabled={inactive}
        aria-busy={busy || undefined}
        aria-describedby={describedBy}
        // The ring closes in exactly the time the hold takes
        style={{ "--hold-ms": `${ms}ms` } as CSSProperties}
        onPointerDown={onPointerDown}
        onPointerUp={release}
        onPointerLeave={release}
        onPointerCancel={release}
        onContextMenu={(e) => holding && e.preventDefault()}
        onBlur={() => {
          release();
          setArmed(false);
        }}
        onKeyDown={onKeyDown}
        onClick={onClick}
      >
        <svg className="fp-hold-ring" aria-hidden="true" focusable="false">
          <rect className="fp-hold-track" x="1" y="1" rx="20" pathLength={1} />
          <rect className="fp-hold-fill" x="1" y="1" rx="20" pathLength={1} />
        </svg>
        <span className="fp-hold-label">{text}</span>
      </button>
      <span className="fp-visually-hidden" role="status">
        {armed ? "Press again to confirm." : ""}
      </span>
    </span>
  );
}
