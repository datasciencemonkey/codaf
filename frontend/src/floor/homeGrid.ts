/**
 * Home's interactive grid (#271), the pure half: which cell a point is in, where the lines fall,
 * and the trail of lit cells. `InteractiveGrid.tsx` draws it.
 *
 * The lines are one SVG pattern, so the page costs the same at 390 px or 5120 px wide; only lit
 * cells are elements, and there are never more than `MAX_LIT` of them.
 */

/** One cell: two of the Floor's 24 px registration pitches. */
export const GRID_CELL = 48;

/** The lit cell plus the ones still fading behind it. */
export const MAX_LIT = 8;

export interface Cell {
  col: number;
  row: number;
}

export interface LitCell extends Cell {
  key: string;
  /** Under the pointer now; false while it fades out. */
  lit: boolean;
}

/** Where the lines fall (0 ≤ phase < size) so that one runs along `edge`. */
export function gridPhase(edge: number, size = GRID_CELL): number {
  return ((edge % size) + size) % size;
}

/** The cell under a point in the grid's box; `origin` is where two lines cross. */
export function cellAt(x: number, y: number, origin: { x: number; y: number }, size = GRID_CELL): Cell {
  return { col: Math.floor((x - origin.x) / size), row: Math.floor((y - origin.y) / size) };
}

const keyOf = ({ col, row }: Cell) => `${col}:${row}`;

/** Light `cell` and let every other one fade; the oldest fading cells go past `max`. */
export function lightCell(trail: readonly LitCell[], cell: Cell, max = MAX_LIT): LitCell[] {
  const key = keyOf(cell);
  const next = trail.filter((c) => c.key !== key).map((c) => (c.lit ? { ...c, lit: false } : c));
  next.push({ ...cell, key, lit: true });
  return next.slice(-max);
}

/** The pointer left: every cell fades. */
export function dimAll(trail: readonly LitCell[]): LitCell[] {
  return trail.some((c) => c.lit) ? trail.map((c) => (c.lit ? { ...c, lit: false } : c)) : [...trail];
}

/** A cell's fade ended: drop it, unless it is lit (that was its fade-in). */
export function settle(trail: LitCell[], key: string): LitCell[] {
  return trail.some((c) => c.key === key && !c.lit) ? trail.filter((c) => c.key !== key) : trail;
}
