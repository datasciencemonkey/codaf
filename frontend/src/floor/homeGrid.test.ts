import { describe, expect, it } from "vitest";
import { cellAt, dimAll, gridPhase, lightCell, settle, type LitCell } from "./homeGrid";

// Home's interactive grid (#271): the pure half. Which cell a pointer is over, where the lines
// fall, and the bounded trail of lit cells that fade out behind it.

describe("Home's grid", () => {
  it("puts a line on the column's edge and finds the cell under a point", () => {
    // The lines run through the Floor column's left edge, wherever the window puts it
    expect([gridPhase(136), gridPhase(0), gridPhase(-20), gridPhase(96)]).toEqual([40, 0, 28, 0]);
    const origin = { x: 40, y: 8 };
    // A point on a line belongs to the cell after it; the band left of the first line is col -1
    expect(cellAt(40, 8, origin)).toEqual({ col: 0, row: 0 });
    expect(cellAt(87.9, 55.9, origin)).toEqual({ col: 0, row: 0 });
    expect(cellAt(88, 56, origin)).toEqual({ col: 1, row: 1 });
    expect(cellAt(12, 4, origin)).toEqual({ col: -1, row: -1 });
  });

  it("lights one cell at a time and keeps at most a few fading behind it", () => {
    const at = (col: number) => ({ col, row: 0 });
    let trail: LitCell[] = lightCell([], at(0));
    trail = lightCell(trail, at(1));
    expect(trail.map((c) => [c.key, c.lit])).toEqual([["0:0", false], ["1:0", true]]);
    // Back over a cell that is still fading: it lights again, never twice
    trail = lightCell(trail, at(0));
    expect(trail.map((c) => [c.key, c.lit])).toEqual([["1:0", false], ["0:0", true]]);
    // A fast sweep never grows the trail past its cap: the oldest fading cell goes first
    for (let col = 2; col < 40; col += 1) trail = lightCell(trail, at(col), 6);
    expect(trail.map((c) => c.key)).toEqual(["34:0", "35:0", "36:0", "37:0", "38:0", "39:0"]);
    expect(trail.filter((c) => c.lit).map((c) => c.key)).toEqual(["39:0"]);
    // The pointer leaves: everything fades; a cell is dropped once its own fade has ended
    trail = dimAll(trail);
    expect(trail.some((c) => c.lit)).toBe(false);
    expect(settle(trail, "36:0").map((c) => c.key)).toEqual(["34:0", "35:0", "37:0", "38:0", "39:0"]);
    // A lit cell's fade-in ending is not its fade-out: it stays
    const lit = lightCell([], at(3));
    expect(settle(lit, "3:0")).toBe(lit);
  });
});
