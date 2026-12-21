/**
 * Where the floating agent composer (the panel's pill, #265) sits, as pure arithmetic.
 *
 * The pill rests in the window's bottom-right corner. The owner may move it: by its frame, or
 * by the grip's arrow keys. It never leaves the window and never covers the top bar. A moved
 * pill is remembered by its distance from the window's nearer edges (`Spot`), so a resize keeps
 * it where it was relative to them; a pill moved back into the corner is not a spot at all.
 *
 * Offsets are CSS `right` / `bottom` in px, the way the pill is placed (it grows upwards).
 *
 * The open panel (dock and wide, #291) moves the same way but only sideways (`lockY`): it keeps
 * the height between the top bar and the bottom margin, its corner is the right edge, and it is
 * always kept by its distance from that edge.
 */

export interface Size {
  width: number;
  height: number;
}

/** The pill's CSS `right` and `bottom`, in px. */
export interface Offsets {
  right: number;
  bottom: number;
}

/** A moved pill: its distance from the nearer side and the nearer top or bottom. */
export interface Spot {
  x: "left" | "right";
  dx: number;
  y: "top" | "bottom";
  dy: number;
}

export interface Room {
  /** The layout viewport (`documentElement.clientWidth` / `clientHeight`). */
  viewport: Size;
  /** The pill's own box. */
  box: Size;
  /** Its distance from every edge in the corner, and the least it keeps from any edge. */
  margin: number;
  /** The top bar's height: the pill stays a margin under it. */
  bar: number;
  /** Sideways only: `bottom` stays at the margin (the open panel spans the window's height). */
  lockY?: boolean;
}

/** One arrow press moves it this far; with Shift, this far. */
export const KEY_STEP = 8;
export const KEY_STEP_BIG = 64;

/** localStorage key: the owner's spot for the pill, per browser. */
export const SPOT_KEY = "pf-agent-pill-spot";
/** localStorage key: the owner's spot for the open panel (dock and wide), per browser (#291). */
export const PANEL_SPOT_KEY = "pf-agent-panel-spot";

/** Spots beyond this many px are not a real window's: stored garbage. */
const MAX_PX = 100_000;

const clampTo = (value: number, low: number, high: number) => Math.max(low, Math.min(high, value));

/** Inside the window by the margin and under the bar; in a window too small for it, the corner. */
export function clampOffsets(o: Offsets, room: Room): Offsets {
  const { viewport, box, margin, bar } = room;
  return {
    right: clampTo(o.right, margin, Math.max(margin, viewport.width - box.width - margin)),
    bottom: room.lockY ? margin : clampTo(o.bottom, margin, Math.max(margin, viewport.height - box.height - bar - margin)),
  };
}

/** Where a spot (or the corner, for none) puts the pill in this window. */
export function offsetsOf(spot: Spot | null, room: Room): Offsets {
  if (!spot) return { right: room.margin, bottom: room.margin };
  const { viewport, box } = room;
  return clampOffsets(
    {
      right: spot.x === "right" ? spot.dx : viewport.width - box.width - spot.dx,
      bottom: spot.y === "bottom" ? spot.dy : viewport.height - box.height - spot.dy,
    },
    room
  );
}

/** The spot to remember for a pill placed at `o`, or null when it sits in the corner. */
export function spotOf(o: Offsets, room: Room): Spot | null {
  const at = clampOffsets(o, room);
  if (Math.abs(at.right - room.margin) < 1 && Math.abs(at.bottom - room.margin) < 1) return null;
  // The open panel is always kept from the right edge: its width changes (Wide, the edge drag,
  // a stretch), and the sheet and the stretch reveal grow it leftwards
  if (room.lockY) return { x: "right", dx: Math.round(at.right), y: "bottom", dy: room.margin };
  const left = room.viewport.width - room.box.width - at.right;
  const top = room.viewport.height - room.box.height - at.bottom;
  return {
    x: at.right <= left ? "right" : "left",
    dx: Math.round(Math.min(at.right, left)),
    y: at.bottom <= top ? "bottom" : "top",
    dy: Math.round(Math.min(at.bottom, top)),
  };
}

/** The pill dragged by (dx, dy) screen px from `o`. */
export function moveBy(o: Offsets, dx: number, dy: number, room: Room): Offsets {
  return clampOffsets({ right: o.right - dx, bottom: o.bottom - dy }, room);
}

/** The pill one arrow press from `o` (Shift: a bigger step), or null for any other key. */
export function nudge(o: Offsets, key: string, shift: boolean, room: Room): Offsets | null {
  const step = shift ? KEY_STEP_BIG : KEY_STEP;
  const delta: Record<string, [number, number]> = {
    ArrowLeft: [-step, 0],
    ArrowRight: [step, 0],
    ArrowUp: [0, -step],
    ArrowDown: [0, step],
  };
  const by = delta[key];
  return by ? moveBy(o, by[0], by[1], room) : null;
}

const isPx = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= MAX_PX;

/** The remembered spot, or null for none or for anything that is not one. */
export function parseSpot(raw: string | null): Spot | null {
  if (!raw) return null;
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  const { x, dx, y, dy } = value as Record<string, unknown>;
  if ((x !== "left" && x !== "right") || (y !== "top" && y !== "bottom") || !isPx(dx) || !isPx(dy)) return null;
  return { x, dx, y, dy };
}

export function serializeSpot(spot: Spot): string {
  return JSON.stringify({ x: spot.x, dx: spot.dx, y: spot.y, dy: spot.dy });
}
