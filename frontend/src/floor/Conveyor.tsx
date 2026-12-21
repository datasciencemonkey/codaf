import { useSyncExternalStore } from "react";
import type { RunView } from "../api/types";
import type { BeltModel } from "./conveyorModel";
import "./conveyor.styles.css";

/**
 * The conveyor (#293): the status glyph of a run that is really working. It is machinery, drawn
 * like the rest of the plan: a belt on two rollers, five stops inside it (the run's five
 * stations), and the work piece, a square in the agent's colour, held at the stop the run has
 * reached. The same square lands in Shipped as the shipped mark.
 *
 * While the run works, everything on it moves (the owner, on #299: "so you can actually see
 * things moving"): the tread's links travel the loop, the five rollers turn with it, and the
 * work piece is held at its stop, then rides the belt towards the next one and a new piece takes
 * its place. All of it is CSS on the SVG, switched on by `data-live` alone: the belt model says
 * the run is working and not quiet, the tab is visible, and motion is allowed. With no
 * `data-live` there is no animation and no frame. The piece's stop itself moves once, when the
 * run's station changes. No script runs per frame.
 */

const REDUCED = "(prefers-reduced-motion: reduce)";

function subscribe(onChange: () => void) {
  document.addEventListener("visibilitychange", onChange);
  const media = typeof window.matchMedia === "function" ? window.matchMedia(REDUCED) : null;
  media?.addEventListener("change", onChange);
  return () => {
    document.removeEventListener("visibilitychange", onChange);
    media?.removeEventListener("change", onChange);
  };
}

/** The page can show motion: the tab is visible and the owner has not asked for less of it. */
const canMove = () =>
  document.visibilityState !== "hidden" && typeof window.matchMedia === "function" && !window.matchMedia(REDUCED).matches;

/** `moving`, held back while the tab is hidden or motion is reduced. */
function useBeltLive(moving: boolean): boolean {
  const allowed = useSyncExternalStore(subscribe, canMove, () => false);
  return moving && allowed;
}

/** The belt's loop: the carrying run, round the right roller, the return run, round the left. */
const BELT = "M5 11H35A4 4 0 0 1 35 19H5A4 4 0 0 1 5 11Z";
const STOPS = [0, 1, 2, 3, 4];
/** One stop to the next, in the picture's units. */
const PITCH = 6;
/** A roller's radius: five of them fill the loop, a hairline apart. */
const ROLLER = 2;
/** The work piece's cycle (16 beats, the ride keyframes), and how far apart two bays' pieces start. */
const RIDE_MS = 1120;
const PHASE_MS = 428;

export function Conveyor({
  belt,
  agent,
  size = "row",
  offset = 0,
}: {
  belt: BeltModel;
  agent: RunView["agent"];
  /** `bay`: twice the size, in the focused bay's head. */
  size?: "row" | "bay";
  /** The bay's number: each bay's piece rides on its own phase, so a list never moves in step. */
  offset?: number;
}) {
  const live = useBeltLive(belt.moving);
  return (
    <svg
      className="fp-belt"
      viewBox="0 0 40 20"
      data-size={size}
      data-agent={agent}
      data-live={live || undefined}
      data-halted={!belt.moving || undefined}
      fill="none"
      aria-hidden="true"
      focusable="false"
      style={{ ["--belt-phase" as string]: `${-((offset * PHASE_MS) % RIDE_MS) || 0}ms` }}
    >
      {/* The tread: links that travel the loop, the carrying run to the right. 84 is the loop's
          length to the unit, so fourteen links close on themselves with no seam */}
      <path className="fp-belt-tread" d={BELT} pathLength={84} />
      {/* The five stops are the belt's rollers: a ring and a spoke each, turning about its own
          centre. Those the run has reached are drawn in ink */}
      {STOPS.map((i) => {
        const cx = 8 + i * PITCH;
        return (
          <g key={i} className="fp-belt-roller" data-reached={i <= belt.station || undefined} style={{ transformOrigin: `${cx}px 15px` }}>
            <circle cx={cx} cy={15} r={ROLLER} />
            <line x1={cx - ROLLER} y1={15} x2={cx + ROLLER} y2={15} />
          </g>
        );
      })}
      {/* The stop the run has reached; the piece on it rides on towards the next (CSS) */}
      <g className="fp-belt-at" style={{ transform: `translateX(${belt.station * PITCH}px)` }}>
        <rect className="fp-belt-piece" x={4.75} y={3.25} width={6.5} height={6.5} />
      </g>
    </svg>
  );
}

/** The Working header's own small belt: it runs while any run under it does, and is gone otherwise. */
export function SectionBelt({ moving }: { moving: boolean }) {
  const live = useBeltLive(moving);
  if (!moving) return null;
  return (
    <svg className="fp-belt fp-belt-section" viewBox="0 0 20 8" data-live={live || undefined} fill="none" aria-hidden="true" focusable="false">
      <path className="fp-belt-tread" d="M4 1.5H16A2.5 2.5 0 0 1 16 6.5H4A2.5 2.5 0 0 1 4 1.5Z" pathLength={42} />
    </svg>
  );
}
