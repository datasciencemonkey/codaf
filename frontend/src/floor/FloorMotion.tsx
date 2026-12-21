import { Component, type RefObject } from "react";
import {
  LAUNCH_TTL_MS,
  markCues,
  planMotion,
  playPlan,
  readFloor,
  type Box,
  type FloorSnapshot,
  type Played,
} from "../motion/floorMotion";
import { getGsap, loadGsap, motionEnabled } from "../motion/gsapMotion";
import "./motion.styles.css";

/**
 * The Floor's motion pass (Floorplan spec §4, #228). It renders nothing: it reads the Floor
 * column's `[data-flip]` blocks just before React writes each commit (`getSnapshotBeforeUpdate`,
 * the FLIP "first") and just after (`componentDidUpdate`, the "last"), and plays what changed
 * (`motion/floorMotion.ts`): a bay arriving from the card that approved it, a run flying to the
 * top of Shipped with one Lava sweep, a card collapsing into its receipt, the owner's turn, a
 * stop, a count.
 *
 * It lives inside `Floor` so it updates in every commit the Floor's data takes part in (runs,
 * approvals, receipts, notices); Needs you and the runs lists are both in the column it reads.
 * A commit that changes the owner's own view (focus, filter, grouping) plays nothing: rows that
 * change identity are not travel. Under reduced motion nothing is measured or moved, and only the
 * colour and outline cues stay.
 */
export interface FloorMotionProps {
  /** Any element inside the Floor column (`.fp-floor`); the whole column is read. */
  anchor: RefObject<Element | null>;
  /** The owner's view: the focused run, the repo filter and the grouping. */
  view: string;
}

type Before = { snapshot: FloorSnapshot; measured: boolean } | null;

const visible = () => typeof document === "undefined" || document.visibilityState !== "hidden";

/**
 * A focused run open as a phone's full-screen sheet (`position: fixed`): a section moving under
 * it would become the sheet's containing block and shrink it, and the Floor behind is covered.
 */
const sheetOpen = (root: Element) => {
  const focused = root.querySelector("[data-focused]");
  return focused !== null && getComputedStyle(focused).position === "fixed";
};

export class FloorMotion extends Component<FloorMotionProps> {
  /** Runs decided here whose bays have not appeared yet, and the card each came from. */
  private launched = new Map<string, { from: Box | null; at: number }>();
  private playing = new Set<Played>();
  private timers = new Set<number>();

  private root(): Element | null {
    const anchor = this.props.anchor.current;
    return anchor?.closest(".fp-floor") ?? anchor?.parentElement ?? null;
  }

  /** A hidden tab queues nothing: whatever is in flight lands, and the end state shows. */
  private onVisibility = () => {
    if (!visible()) for (const p of Array.from(this.playing)) p.finish();
  };

  componentDidMount(): void {
    void loadGsap();
    document.addEventListener("visibilitychange", this.onVisibility);
  }

  componentWillUnmount(): void {
    document.removeEventListener("visibilitychange", this.onVisibility);
    for (const p of Array.from(this.playing)) p.stop();
    for (const t of this.timers) window.clearTimeout(t);
  }

  getSnapshotBeforeUpdate(prev: FloorMotionProps): Before {
    const root = this.root();
    if (!root || prev.view !== this.props.view) return null;
    const measured = motionEnabled() && visible() && !sheetOpen(root);
    return { snapshot: readFloor(root, measured ? getGsap() : null).snapshot, measured };
  }

  componentDidUpdate(_prev: FloorMotionProps, _state: unknown, before: Before): void {
    const root = this.root();
    if (!before || !root) return;
    const now = Date.now();
    for (const [id, l] of this.launched) if (now - l.at > LAUNCH_TTL_MS) this.launched.delete(id);
    const origins = new Map(Array.from(this.launched, ([id, l]) => [id, l.from] as const));

    const gsap = getGsap();
    const moving = before.measured && gsap !== null && motionEnabled() && visible() && !sheetOpen(root);
    const read = readFloor(root, moving ? gsap : null);
    const plan = planMotion(before.snapshot, read.snapshot, origins);
    for (const l of plan.launches) this.launched.set(l.runId, { from: l.from, at: now });
    for (const s of plan.spawns) this.launched.delete(s.key.slice("run:".length));

    // Ghosts go in the stage, so they pass under the agent panel and dim with a covered Floor
    const host = root.closest(".fp-stage") ?? document.body;
    const played = moving ? playPlan(gsap, plan, read, host, () => played && this.playing.delete(played)) : null;
    if (played) this.playing.add(played);
    markCues(plan, read.blocks, played !== null, this.later);
  }

  private later = (fn: () => void, ms: number) => {
    const t = window.setTimeout(() => {
      this.timers.delete(t);
      fn();
    }, ms);
    this.timers.add(t);
  };

  render(): null {
    return null;
  }
}
