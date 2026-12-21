import { useRef } from "react";
import type { RunView } from "../api/types";
import { STATIONS, trackOf, type GitHubState } from "./runsModel";
import { MarkShape } from "./StateMark";
import "./runs.styles.css";

/**
 * A run's five stations (Floorplan spec §2.3): Queued → Sandbox → Working → Publishing →
 * Shipped, drawn like a line on a plan. Reached stations are filled dots joined by solid
 * segments; the current station carries the run's own state mark (the same authored shapes as
 * `StateMark`); what is still to come is a dashed line and hollow rings, and a stopped run's
 * track fades out past the station where it stopped.
 *
 * Motion is state-driven and CSS-only (§4.2 #3–#5): a segment draws in (stroke-dashoffset) and
 * the mark slides on when the run reaches a new station; one tick travels the active segment
 * when a real new event arrives; a working run with no event for a minute goes hollow ("quiet").
 * Nothing loops, and under reduced motion every change is instant.
 */

type TrackRun = Pick<
  RunView,
  "state" | "stage" | "queue_position" | "event_count" | "last_event_at" | "attempt" | "needs_you" | "agent"
> &
  Partial<Pick<RunView, "waiting_for_sandbox">>;

const ROW = { pad: 8, pitch: 26, height: 16 } as const;
const LABELLED = { pad: 32, pitch: 72, height: 40 } as const;
const CY = 8;
/** The gap a segment leaves either side of a station. */
const GAP = 6;
const IN_FLIGHT = new Set(["queued", "starting", "working", "publishing", "waiting"]);

export function StationTrack({
  run,
  now,
  eventCount = run.event_count,
  labelled = false,
  github,
}: {
  run: TrackRun;
  now: number;
  /** The live count, when the focused bay's stream is ahead of the last poll. */
  eventCount?: number;
  /** Name every station under the track (the focused bay). */
  labelled?: boolean;
  /** The install's GitHub, for what a run held for it says (#258). */
  github?: GitHubState | null;
}) {
  const track = trackOf({ ...run, event_count: eventCount }, now, github);
  const g = labelled ? LABELLED : ROW;
  const x = (i: number) => g.pad + i * g.pitch;
  const width = g.pad * 2 + 4 * g.pitch;
  const len = g.pitch - GAP * 2;
  const inFlight = IN_FLIGHT.has(track.mark) && track.reached < 4;
  const ended = !inFlight && track.reached < 4;

  // A tick only for an event this track saw arrive, never for the count it was first drawn with
  const firstCount = useRef(eventCount);
  const tick = inFlight && eventCount > firstCount.current ? eventCount : null;

  const status = (i: number) =>
    i < track.reached ? "done" : i === track.reached ? "current" : ended ? "ended" : "todo";

  return (
    <span
      className={labelled ? "fp-track fp-track-labelled" : "fp-track"}
      data-mark={track.mark}
      data-agent={run.agent}
      data-quiet={track.quiet || undefined}
    >
      <svg
        className="fp-track-svg"
        viewBox={`0 0 ${width} ${g.height}`}
        width={width}
        height={g.height}
        role="img"
        aria-label={track.label}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
      >
        {[0, 1, 2, 3].map((i) => (
          <g key={i} className="fp-track-seg" data-done={i < track.reached || undefined} data-ended={ended && i >= track.reached ? true : undefined}>
            <line className="fp-track-rest" x1={x(i) + GAP} x2={x(i + 1) - GAP} y1={CY} y2={CY} />
            <line
              className="fp-track-fill"
              x1={x(i) + GAP}
              x2={x(i + 1) - GAP}
              y1={CY}
              y2={CY}
              strokeDasharray={len}
              style={{ strokeDashoffset: i < track.reached ? 0 : len }}
            />
          </g>
        ))}
        {STATIONS.map((name, i) => {
          const s = status(i);
          if (s !== "current") {
            return <circle key={name} className="fp-track-node" data-station={s} cx={x(i)} cy={CY} r={3} />;
          }
          return (
            <g
              key={name}
              className="fp-track-mark"
              data-station={s}
              data-mark={track.mark}
              style={{ transform: `translate(${x(i) - 8}px, ${CY - 8}px)` }}
            >
              {/* "Quiet": the working mark goes hollow (§4.2 #5) */}
              <MarkShape mark={track.quiet ? "queued" : track.mark} />
            </g>
          );
        })}
        {tick !== null && (
          <circle
            key={tick}
            className="fp-track-tick"
            cx={x(track.reached) + GAP}
            cy={CY}
            r={1.75}
            style={{ ["--tick-run" as string]: `${len}px` }}
          />
        )}
        {labelled &&
          STATIONS.map((name, i) => (
            <text
              key={name}
              className="fp-track-label"
              x={x(i)}
              y={34}
              textAnchor="middle"
              data-reached={i <= track.reached || undefined}
            >
              {name}
            </text>
          ))}
      </svg>
      <span className="fp-track-caption">{track.caption}</span>
    </span>
  );
}
