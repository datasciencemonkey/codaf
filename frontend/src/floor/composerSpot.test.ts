import { describe, expect, it } from "vitest";
import { moveBy, nudge, offsetsOf, parseSpot, serializeSpot, spotOf, type Room } from "./composerSpot";

// #265: the floating agent composer (the pill). Where it sits, how it moves and what is kept.

const room: Room = { viewport: { width: 1440, height: 900 }, box: { width: 360, height: 120 }, margin: 24, bar: 56 };
const corner = { right: 24, bottom: 24 };

describe("where the composer sits", () => {
  it("sits in the bottom-right corner until moved, and never leaves the window or covers the top bar", () => {
    expect(offsetsOf(null, room)).toEqual(corner);
    // Past every edge: back inside by the margin, and under the 56 px bar
    expect(offsetsOf({ x: "left", dx: -400, y: "top", dy: -300 }, room)).toEqual({ right: 1440 - 360 - 24, bottom: 900 - 120 - 56 - 24 });
    expect(offsetsOf({ x: "right", dx: 5000, y: "bottom", dy: 0 }, room)).toEqual({ right: 1440 - 360 - 24, bottom: 24 });
    // A window smaller than the composer: it keeps to the corner rather than going off screen
    expect(offsetsOf({ x: "left", dx: 24, y: "top", dy: 80 }, { ...room, viewport: { width: 300, height: 150 } })).toEqual(corner);
  });

  it("keeps a moved composer at its distance from the nearer edges, so a resize leaves it there", () => {
    // Near the top-left
    const topLeft = spotOf({ right: 1440 - 360 - 40, bottom: 900 - 120 - 100 }, room);
    expect(topLeft).toEqual({ x: "left", dx: 40, y: "top", dy: 100 });
    const wider = { ...room, viewport: { width: 2560, height: 1440 } };
    expect(offsetsOf(topLeft, wider)).toEqual({ right: 2560 - 360 - 40, bottom: 1440 - 120 - 100 });
    // Near the bottom-right, a little in
    const lowRight = spotOf({ right: 200, bottom: 60 }, room);
    expect(lowRight).toEqual({ x: "right", dx: 200, y: "bottom", dy: 60 });
    expect(offsetsOf(lowRight, wider)).toEqual({ right: 200, bottom: 60 });
    // Dragged back into the corner is the same as the reset: nothing to keep
    expect(spotOf(corner, room)).toBeNull();
  });

  it("follows a drag and the grip's arrow keys (Shift for bigger steps), never past an edge", () => {
    expect(moveBy(corner, -300, -200, room)).toEqual({ right: 324, bottom: 224 });
    expect(moveBy(corner, 100, 100, room)).toEqual(corner);
    expect(nudge(corner, "ArrowLeft", false, room)).toEqual({ right: 32, bottom: 24 });
    expect(nudge(corner, "ArrowUp", true, room)).toEqual({ right: 24, bottom: 88 });
    expect(nudge({ right: 100, bottom: 100 }, "ArrowRight", true, room)).toEqual({ right: 36, bottom: 100 });
    expect(nudge(corner, "ArrowDown", false, room)).toEqual(corner);
    expect(nudge(corner, "Enter", false, room)).toBeNull();
  });
});

describe("where the open panel sits (#291)", () => {
  it("moves only sideways: it keeps the height between the bar and the bottom, and the right edge is its corner", () => {
    const open: Room = { ...room, box: { width: 400, height: 900 - 88 - 24 }, lockY: true };
    expect(moveBy(corner, -500, -300, open)).toEqual({ right: 524, bottom: 24 });
    expect(nudge({ right: 524, bottom: 24 }, "ArrowUp", true, open)).toEqual({ right: 524, bottom: 24 });
    // Kept from the right edge even past the middle: widening (Wide, the edge, a stretch) grows
    // it leftwards, as the sheet and the reveal expect
    expect(spotOf({ right: 524, bottom: 24 }, open)).toEqual({ x: "right", dx: 524, y: "bottom", dy: 24 });
    expect(spotOf({ right: 1000, bottom: 24 }, open)).toEqual({ x: "right", dx: 1000, y: "bottom", dy: 24 });
    expect(offsetsOf({ x: "left", dx: 40, y: "top", dy: 300 }, open)).toEqual({ right: 1440 - 400 - 40, bottom: 24 });
    expect(spotOf({ right: 24, bottom: 200 }, open)).toBeNull();
  });
});

describe("the remembered spot", () => {
  it("reads back what it wrote and ignores anything else in storage", () => {
    const spot = { x: "left", dx: 40, y: "top", dy: 100 } as const;
    expect(parseSpot(serializeSpot(spot))).toEqual(spot);
    for (const raw of [
      null,
      "",
      "not json",
      "[]",
      "null",
      "42",
      '{"x":"left","dx":40,"y":"top"}',
      '{"x":"middle","dx":40,"y":"top","dy":100}',
      '{"x":"left","dx":"40","y":"top","dy":100}',
      '{"x":"left","dx":-1,"y":"top","dy":100}',
      '{"x":"left","dx":40,"y":"top","dy":1e9}',
      '{"x":"left","dx":40,"y":"top","dy":null}',
    ]) {
      expect(parseSpot(raw), String(raw)).toBeNull();
    }
  });
});
