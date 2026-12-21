import type { RunView } from "../api/types";
import { trackOf } from "./runsModel";

/**
 * The conveyor as pure data (#293): the status glyph of a run that is really working. A belt is
 * drawn only for `running` and `publishing`; its work piece sits at the run's station (the same
 * five as the track), and the belt moves only while the run shows signs of work. A working run
 * with no event for a minute ("quiet") keeps its belt, halted.
 */

export interface BeltModel {
  /** The station the work piece sits at, 0 (Queued) to 4 (Shipped). */
  station: number;
  /** The belt runs: the run is working and not quiet. */
  moving: boolean;
}

type BeltRun = Pick<RunView, "state" | "stage" | "queue_position" | "event_count" | "last_event_at" | "attempt" | "needs_you">;

export function beltOf(run: BeltRun, now: number): BeltModel | null {
  if (run.state !== "running" && run.state !== "publishing") return null;
  const track = trackOf(run, now);
  return { station: track.reached, moving: !track.quiet };
}

/** At least one of these runs has a moving belt: what the Working header's own belt shows. */
export function anyBeltMoving(runs: readonly BeltRun[], now: number): boolean {
  return runs.some((r) => beltOf(r, now)?.moving === true);
}
