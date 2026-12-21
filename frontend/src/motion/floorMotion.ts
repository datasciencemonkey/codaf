/**
 * The Floor's motion (Floorplan spec §4, #228), on the shared GSAP runtime
 * (`gsapMotion.ts`: the lazy `loadGsap()` chunk, `motionEnabled()` for reduced motion).
 *
 * One clock and one curve: every duration is a number of 70 ms beats (`--dur-1` … `--dur-4`),
 * every tween eases on `--ease-out`, and `--ease-snap` is used for exactly two moments, approve
 * and ship.
 *
 * How it runs: `FloorMotion` (floor/FloorMotion.tsx) reads the Floor's `[data-flip]` blocks just
 * before React writes a commit (`readFloor`) and again just after, and `planMotion` turns the two
 * snapshots into what to play. Every entry in a plan names the real state change behind it: a run
 * moved, shipped, stopped or turned to the owner; a card was decided or arrived; a count changed.
 * `playPlan` plays one commit as one timeline that lands with no inline style left behind. A
 * newer commit that moves anything takes over every block still in flight and flies it on from
 * where it is on screen, on its own timing (interruptible, siblings in step); what it does not
 * move (a snap, a ring, a sweep) lands as it was. `markCues` sets the cues that are colour or
 * outline, not movement, so they stay under reduced motion. Nothing loops, and an element is
 * interactive where it lands from the first frame.
 */
import { BEAT_MS, DUR, EASE_OUT, EASE_SNAP } from "./curves";
import type { Gsap } from "./gsapMotion";

export { BEAT_MS, DUR, EASE_OUT, EASE_SNAP, cubicBezier } from "./curves";

const BEAT = BEAT_MS / 1000;

/** How long a run approved here keeps the card it came from, waiting for its bay to appear. */
export const LAUNCH_TTL_MS = 10_000;
/** A spawned bay's outline under reduced motion (§4.2 #2). */
export const SPAWN_OUTLINE_MS = 1_000;
/**
 * A run that needs the owner for these reasons did not turn to them: a stopped run brings its
 * own card, and one held for GitHub waits on the Next line's Connect (#258).
 */
const NOT_A_TURN: ReadonlySet<string> = new Set(["stopped", "connect_github"]);

/** A bay that turned to the owner keeps the Lava colour this long, then is ink again (§4.2 #8). */
export const TURN_MS = 2_000;

/* ------------------------------------------------------------------ */
/* Snapshots                                                           */
/* ------------------------------------------------------------------ */

/** A rectangle in document coordinates (so a scroll between two reads moves nothing). */
export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * One `[data-flip]` block. `kind` is `data-flip-kind`: a run's `bay` (Working), `shipped` or
 * `stopped` row, a Needs-you `card` or `stop-card`, the `receipt` a card collapses into, a
 * `section`, or any other `block`.
 */
export interface FlipNode {
  key: string;
  kind: string;
  /** The nearest `[data-flip]` ancestor, whose own move this block's move includes. */
  parent: string | null;
  /**
   * Where the block sits in the layout, read with every in-flight transform lifted. Null when
   * nothing was measured (reduced motion, GSAP not here, a hidden tab).
   */
  rect: Box | null;
  /** How far an earlier commit's flight still has it from `rect` (its own translate, px). */
  offset?: { x: number; y: number };
  /** A run's `RunView.state`. */
  state?: string;
  /** A run's `needs_you.reason`, when it needs the owner. */
  needs?: string;
  /** A receipt's verb. */
  verb?: string;
  /** The runs a receipt's decision launched (the write's reply). */
  launched?: string[];
}

export interface FloorSnapshot {
  nodes: Map<string, FlipNode>;
  /** Every `[data-tick]` count, as a number. */
  counts: Map<string, number>;
  viewport: Box;
}

export interface FloorRead {
  snapshot: FloorSnapshot;
  blocks: Map<string, HTMLElement>;
  counters: Map<string, HTMLElement>;
}

/**
 * Reads the Floor's blocks and counts. With `gsap` (motion on) it also measures each block where
 * it sits in the layout (one layout read, every in-flight transform lifted for the read and put
 * back before anything paints), and notes how far a block still in flight is from there. A block
 * part-way through a snap is never mistaken for one that moved.
 */
export function readFloor(root: Element, gsap: Gsap | null): FloorRead {
  const sx = window.scrollX;
  const sy = window.scrollY;
  const lifted: [HTMLElement | SVGElement, string][] = [];
  const offsets = new Map<Element, { x: number; y: number }>();
  if (gsap) {
    for (const el of owners.keys()) {
      if (!(el instanceof HTMLElement || el instanceof SVGElement) || !el.style.transform) continue;
      offsets.set(el, { x: Number(gsap.getProperty(el, "x")) || 0, y: Number(gsap.getProperty(el, "y")) || 0 });
      lifted.push([el, el.style.transform]);
      el.style.transform = "none";
    }
  }
  const nodes = new Map<string, FlipNode>();
  const blocks = new Map<string, HTMLElement>();
  for (const el of Array.from(root.querySelectorAll<HTMLElement>("[data-flip]"))) {
    const d = el.dataset;
    const r = gsap ? el.getBoundingClientRect() : null;
    const up = el.parentElement?.closest<HTMLElement>("[data-flip]");
    nodes.set(d.flip!, {
      key: d.flip!,
      kind: d.flipKind ?? "block",
      parent: up && root.contains(up) ? up.dataset.flip! : null,
      rect: r ? { x: r.left + sx, y: r.top + sy, w: r.width, h: r.height } : null,
      state: d.state,
      needs: d.needs,
      verb: d.verb,
      launched: d.launched ? d.launched.split(" ").filter(Boolean) : undefined,
      offset: offsets.get(el),
    });
    blocks.set(d.flip!, el);
  }
  for (const [el, transform] of lifted) el.style.transform = transform;
  const counts = new Map<string, number>();
  const counters = new Map<string, HTMLElement>();
  for (const el of Array.from(root.querySelectorAll<HTMLElement>("[data-tick]"))) {
    const n = Number(el.textContent);
    if (Number.isFinite(n)) counts.set(el.dataset.tick!, n);
    counters.set(el.dataset.tick!, el);
  }
  return {
    snapshot: { nodes, counts, viewport: { x: sx, y: sy, w: window.innerWidth, h: window.innerHeight } },
    blocks,
    counters,
  };
}

/* ------------------------------------------------------------------ */
/* The plan                                                            */
/* ------------------------------------------------------------------ */

export interface Slide {
  key: string;
  /** Where the block was, relative to where it is now (px). */
  dx: number;
  dy: number;
  delay: number;
  duration: number;
}

export interface MotionPlan {
  /** FLIP: blocks that moved slide from where they were (§4.1 #4: transform only). */
  slides: Slide[];
  /** How long this commit's layout change takes (s): one flight's length when a run ships or spawns, else 4 beats. */
  pace: number;
  /** A decided card collapses into its receipt (§4.2 #10, #11); `snap` for all but a deny. */
  collapses: { key: string; from: Box; snap: boolean }[];
  /** The runs a decision launched, and the card they came from (remembered for their bays). */
  launches: { runId: string; from: Box | null }[];
  /** A launched run's bay arrives from its card (§4.2 #2). */
  spawns: { key: string; from: Box | null; delay: number }[];
  /** A run reached Shipped (§4.2 #12): one Lava sweep per refresh, a beat apart. */
  ships: { key: string; sweep: boolean; delay: number }[];
  /** The owner's turn (§4.2 #8): a bay whose run now needs them, a card that just arrived. */
  turns: string[];
  /** Needs you grows by a new card or section (§4.2 #8). */
  grows: string[];
  /** A run stopped: its amber edge fades in (§4.2 #13). */
  stops: string[];
  /** A count changed (§4.2 #25). */
  ticks: { key: string; up: boolean }[];
}

const RUN_KINDS = new Set(["bay", "shipped", "stopped"]);
const CARD_KINDS = new Set(["card", "stop-card"]);

const onScreen = (r: Box, v: Box) => r.y < v.y + v.h && r.y + r.h > v.y && r.x < v.x + v.w && r.x + r.w > v.x;

const runIdOf = (key: string) => (key.startsWith("run:") ? key.slice(4) : null);

/**
 * What one commit plays, from the Floor read just before it and just after. `launched` holds the
 * runs decided here whose bays have not appeared yet, with the card each came from.
 */
export function planMotion(before: FloorSnapshot, after: FloorSnapshot, launched: ReadonlyMap<string, Box | null>): MotionPlan {
  const plan: MotionPlan = {
    slides: [],
    pace: DUR[2],
    collapses: [],
    launches: [],
    spawns: [],
    ships: [],
    turns: [],
    grows: [],
    stops: [],
    ticks: [],
  };
  const origins = new Map(launched);

  for (const node of after.nodes.values()) {
    const was = before.nodes.get(node.key);
    if (node.kind === "receipt" && node.launched && (!was || CARD_KINDS.has(was.kind))) {
      for (const runId of node.launched) {
        plan.launches.push({ runId, from: was?.rect ?? null });
        origins.set(runId, was?.rect ?? null);
      }
    }
  }

  for (const node of after.nodes.values()) {
    const was = before.nodes.get(node.key);
    if (!was) {
      const runId = runIdOf(node.key);
      if (runId !== null && RUN_KINDS.has(node.kind) && origins.has(runId)) {
        plan.spawns.push({ key: node.key, from: origins.get(runId) ?? null, delay: plan.spawns.length * BEAT });
      } else if (CARD_KINDS.has(node.kind)) {
        plan.grows.push(node.key);
        if (node.kind === "card") plan.turns.push(node.key);
        else plan.stops.push(node.key);
      } else if (node.kind === "section") {
        plan.grows.push(node.key);
      }
      continue;
    }
    if (node.kind === "receipt" && CARD_KINDS.has(was.kind) && was.rect && node.rect) {
      plan.collapses.push({ key: node.key, from: was.rect, snap: node.verb !== "denied" });
    }
    if (was.kind === "bay" && node.kind === "shipped") plan.ships.push({ key: node.key, sweep: false, delay: 0 });
    if (runIdOf(node.key) !== null) {
      if (was.state !== undefined && was.state !== "failed" && node.state === "failed") plan.stops.push(node.key);
      if (!was.needs && node.needs && !NOT_A_TURN.has(node.needs)) plan.turns.push(node.key);
    }
  }

  // The newest shipped row is the upper one: it gets the refresh's one sweep
  plan.ships.sort((a, b) => (after.nodes.get(a.key)!.rect?.y ?? 0) - (after.nodes.get(b.key)!.rect?.y ?? 0));
  plan.ships.forEach((s, i) => Object.assign(s, { sweep: i === 0, delay: i * BEAT }));

  // FLIP: what moved in the layout, each block by its own share of the move (a parent carries its
  // children). Every block still in flight from an earlier commit flies on from where it is on
  // screen (its own offset added), on this commit's timing, so siblings never fall out of step
  const delta = new Map<string, { dx: number; dy: number }>();
  for (const node of after.nodes.values()) {
    const was = before.nodes.get(node.key);
    if (was?.rect && node.rect) delta.set(node.key, { dx: was.rect.x - node.rect.x, dy: was.rect.y - node.rect.y });
  }
  plan.pace = plan.ships.length > 0 || plan.spawns.length > 0 ? DUR[3] : DUR[2];
  const far = (x: number, y: number) => Math.abs(x) >= 0.5 || Math.abs(y) >= 0.5;
  const shares = Array.from(delta, ([key, d]) => {
    const parent = delta.get(after.nodes.get(key)!.parent ?? "");
    return { key, dx: d.dx - (parent?.dx ?? 0), dy: d.dy - (parent?.dy ?? 0) };
  });
  // A commit that moved nothing leaves every flight in progress to land as it was
  const moved = shares.some((s) => far(s.dx, s.dy));
  for (const share of moved ? shares : []) {
    const { key } = share;
    const node = after.nodes.get(key)!;
    const was = before.nodes.get(key)!;
    const dx = share.dx + (was.offset?.x ?? 0);
    const dy = share.dy + (was.offset?.y ?? 0);
    if (!far(dx, dy)) continue;
    if (!onScreen(was.rect!, after.viewport) && !onScreen(node.rect!, after.viewport)) continue;
    const ship = plan.ships.find((s) => s.key === key);
    plan.slides.push({
      key,
      dx,
      dy,
      delay: ship ? ship.delay : 0,
      duration: plan.pace,
    });
  }

  for (const [key, n] of after.counts) {
    const was = before.counts.get(key);
    if (was !== undefined && was !== n) plan.ticks.push({ key, up: n > was });
  }
  return plan;
}

/* ------------------------------------------------------------------ */
/* Playing a plan                                                      */
/* ------------------------------------------------------------------ */

const SVG = "http://www.w3.org/2000/svg";

/** Document box to the viewport's, for the fixed ghost frame. */
const toView = (b: Box, v: Box): Box => ({ x: b.x - v.x, y: b.y - v.y, w: b.w, h: b.h });

/** The approval card's two registration corners (top-left, bottom-right, 10 px) round a box. */
function cornersPath(b: Box): string {
  const t = Math.min(10, b.w / 2, b.h / 2);
  const [l, r, top, bottom] = [b.x + 0.5, b.x + b.w - 0.5, b.y + 0.5, b.y + b.h - 0.5];
  return `M${l} ${top + t}V${top}H${l + t}M${r - t} ${bottom}H${r}V${bottom - t}`;
}

/**
 * The card's registration corners travelling from one rect to another over the Floor: how a card
 * becomes its receipt or its run's bay without stretching either one's text, and without a full
 * box that would read as a torn card as it crosses others. Drawn in SVG (the path is rewritten
 * each frame, so the stroke stays 1 px at any size), only as big as the area it crosses; it takes
 * no input and is removed when it lands.
 */
function ghostFrame(
  tl: ReturnType<Gsap["timeline"]>,
  host: Element,
  from: Box,
  to: Box,
  at: number,
  travel: number,
  ghosts: Element[]
): void {
  const x = Math.floor(Math.min(from.x, to.x));
  const y = Math.floor(Math.min(from.y, to.y));
  const w = Math.ceil(Math.max(from.x + from.w, to.x + to.w)) - x;
  const h = Math.ceil(Math.max(from.y + from.h, to.y + to.h)) - y;
  const local = (b: Box): Box => ({ x: b.x - x, y: b.y - y, w: b.w, h: b.h });
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", "fp-flip-ghost");
  svg.setAttribute("aria-hidden", "true");
  Object.assign(svg.style, { left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${h}px` });
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("class", "fp-flip-ghost-frame");
  const box = local(from);
  path.setAttribute("d", cornersPath(box));
  svg.appendChild(path);
  host.appendChild(svg);
  ghosts.push(svg);
  tl.to(box, { ...local(to), duration: travel, ease: EASE_OUT, onUpdate: () => path.setAttribute("d", cornersPath(box)) }, at);
  tl.to(svg, { opacity: 0, duration: DUR[1], ease: EASE_OUT }, at + travel);
}

/**
 * Which commit's timeline is moving an element. A newer commit takes over only the elements it
 * moves (killing their tweens, then starting from where they are on screen); everything else keeps
 * landing on the older timeline, so a refresh right after a decision never cuts its collapse short.
 */
const owners = new Map<Element, symbol>();

/** True while any commit's timeline is still moving something. */
export const motionInFlight = () => owners.size > 0;

export interface Played {
  /** Lands the timeline at once (a hidden tab: nothing is queued, the end state shows). */
  finish(): void;
  /** Stops it where it is and clears what it wrote (an unmount). */
  stop(): void;
}

/**
 * Plays one commit's plan as one timeline, its ghosts in `host`. When it lands, every inline style
 * it wrote is cleared and every ghost removed. `onDone` runs once, however it ends. Null: nothing
 * to play.
 */
export function playPlan(gsap: Gsap, plan: MotionPlan, read: FloorRead, host: Element, onDone: () => void = () => {}): Played | null {
  const { blocks, counters, snapshot } = read;
  const view = snapshot.viewport;
  const token = Symbol("commit");
  const touched = new Set<Element>();
  const ghosts: Element[] = [];
  const flying: HTMLElement[] = [];
  let done = false;
  const settle = () => {
    if (done) return;
    done = true;
    // Mine, or nobody's any more (a newer commit took it over and has already landed)
    const mine = Array.from(touched).filter((el) => owners.get(el) === token || !owners.has(el));
    if (mine.length) gsap.set(mine, { clearProps: "transform,opacity,clipPath" });
    for (const el of mine) {
      owners.delete(el);
      // GSAP keeps an SVG element's transform origin as its own style and attribute
      if (el instanceof SVGElement) {
        el.style.removeProperty("transform-origin");
        el.removeAttribute("data-svg-origin");
      }
    }
    for (const g of ghosts) g.remove();
    for (const el of flying) if (owners.get(el) === undefined) delete el.dataset.flying;
    onDone();
  };
  const tl = gsap.timeline({ onComplete: settle });
  const fromTo = (el: Element | null | undefined, from: object, to: object, at: number) => {
    if (!el) return;
    if (owners.has(el) && owners.get(el) !== token) {
      // Interruptible: the newer state takes over what it re-tweens, from wherever it is; the
      // older timeline lands its other tweens (a snap, a reveal) as it was, and a flight's mark
      // comes along so whichever lands last takes it off
      gsap.killTweensOf(el, Object.keys(from).join(","));
      if (el instanceof HTMLElement && el.dataset.flying !== undefined) flying.push(el);
    }
    owners.set(el, token);
    touched.add(el);
    tl.fromTo(el, from, to, at);
  };
  const shipping = new Set(plan.ships.map((s) => s.key));

  for (const s of plan.slides) {
    const el = blocks.get(s.key);
    if (!el) continue;
    // A shipped row travels over the bays between: above them, on the canvas, for the flight
    if (shipping.has(s.key)) {
      el.dataset.flying = "";
      flying.push(el);
    }
    const ease = shipping.has(s.key) ? EASE_SNAP : EASE_OUT;
    fromTo(el, { x: s.dx, y: s.dy }, { x: 0, y: 0, duration: s.duration, ease }, s.delay);
  }

  // The decision lands: the card's corners close on its receipt while what sat under it slides
  // up (same start, length and curve); an approve's receipt snaps as it lands (2 beats), a deny's
  // fades in with no snap
  for (const c of plan.collapses) {
    const el = blocks.get(c.key);
    const to = snapshot.nodes.get(c.key)?.rect;
    if (!el || !to) continue;
    if (c.snap) fromTo(el, { scale: 0.97 }, { scale: 1, duration: DUR[1], ease: EASE_SNAP }, 0);
    else fromTo(el, { opacity: 0 }, { opacity: 1, duration: DUR[2], ease: EASE_OUT }, 0);
    ghostFrame(tl, host, toView(c.from, view), toView(to, view), 0, plan.pace, ghosts);
  }

  // A new block opens from its top edge exactly as what is under it slides down to make room
  // (same start, length and curve), so the two never overlap
  const reveal = (el: Element | undefined, at: number) =>
    fromTo(el, { clipPath: "inset(0px 0px 100% 0px)" }, { clipPath: "inset(0px 0px 0% 0px)", duration: plan.pace, ease: EASE_OUT }, at);
  for (const key of plan.grows) reveal(blocks.get(key), 0);

  for (const key of plan.turns) {
    const ring = blocks.get(key)?.querySelector(".fp-mark-ping");
    fromTo(ring, { opacity: 0.9, scale: 1 }, { opacity: 0, scale: 2.25, transformOrigin: "50% 50%", duration: DUR[4], ease: EASE_OUT }, 0);
  }

  for (const s of plan.spawns) {
    const el = blocks.get(s.key);
    const to = snapshot.nodes.get(s.key)?.rect;
    if (!el || !to || !s.from || !onScreen(to, view)) continue;
    // The card's corners land on the bay as the bay opens into the room the rows make for it
    ghostFrame(tl, host, toView(s.from, view), toView(to, view), s.delay, plan.pace, ghosts);
    reveal(el, s.delay);
  }

  for (const s of plan.ships) {
    const sweep = s.sweep ? blocks.get(s.key)?.querySelector(".fp-ship-sweep") : null;
    if (!sweep) continue;
    // One Lava hairline sweeps the bottom edge as the row lands, then fades (700 ms in all)
    fromTo(sweep, { scaleX: 0, opacity: 1 }, { scaleX: 1, duration: DUR[3], ease: EASE_OUT }, s.delay + DUR[2]);
    tl.to(sweep, { opacity: 0, duration: DUR[2], ease: EASE_OUT }, s.delay + DUR[2] + DUR[3]);
  }

  for (const t of plan.ticks) {
    fromTo(counters.get(t.key), { y: t.up ? 6 : -6, opacity: 0.25 }, { y: 0, opacity: 1, duration: DUR[2], ease: EASE_OUT }, 0);
  }

  if (tl.getChildren().length === 0) {
    tl.kill();
    return null;
  }
  return {
    finish: () => {
      if (!done) tl.progress(1);
      settle();
    },
    stop: () => {
      tl.kill();
      settle();
    },
  };
}

/**
 * The cues that are not movement, so they stay under reduced motion (§4.1 #8): a spawned bay's
 * outline when it did not travel from its card, a bay's Lava turn colour, a stop's edge. Each is
 * a data attribute the Floor's sheets draw, taken off again `later`.
 */
export function markCues(
  plan: MotionPlan,
  blocks: ReadonlyMap<string, HTMLElement>,
  travelled: boolean,
  later: (fn: () => void, ms: number) => void
): void {
  const flag = (key: string, attr: string, ms: number) => {
    const el = blocks.get(key);
    if (!el) return;
    el.setAttribute(attr, "");
    later(() => el.removeAttribute(attr), ms);
  };
  for (const s of plan.spawns) if (!travelled || !s.from) flag(s.key, "data-spawned", SPAWN_OUTLINE_MS);
  for (const key of plan.turns) if (runIdOf(key) !== null) flag(key, "data-turn", TURN_MS);
  for (const key of plan.stops) flag(key, "data-just-stopped", DUR[2] * 1000 + 40);
}
