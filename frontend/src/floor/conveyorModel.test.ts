import { describe, expect, it } from "vitest";
import { FAKE_NOW, fakeRunView } from "../api/fake/runView.fake";
import { anyBeltMoving, beltOf } from "./conveyorModel";
import { QUIET_MS } from "./runsModel";

// #293: the conveyor is the status glyph of a run that is really working. It is drawn only for
// `running` and `publishing`, its work piece sits at the run's station, and the belt moves only
// while the run shows signs of work.

const quiet = new Date(FAKE_NOW - QUIET_MS).toISOString();

describe("beltOf", () => {
  it("draws a belt only for a run that is working or publishing", () => {
    const drawn = (state: string) => beltOf(fakeRunView({ state: state as never }), FAKE_NOW) !== null;
    expect(["running", "publishing"].every(drawn)).toBe(true);
    expect(
      ["queued", "dispatched", "awaiting_input", "needs_human", "paused_auth", "in_review", "done", "failed", "cancelled", "closed_unmerged"].some(drawn)
    ).toBe(false);
  });

  it("puts the work piece at the run's station and moves the belt while events arrive", () => {
    expect(beltOf(fakeRunView({ state: "running", stage: "working" }), FAKE_NOW)).toEqual({ station: 2, moving: true });
    expect(beltOf(fakeRunView({ state: "publishing", stage: "publishing" }), FAKE_NOW)).toEqual({ station: 3, moving: true });
  });

  it("halts the belt of a working run that has gone quiet", () => {
    expect(beltOf(fakeRunView({ last_event_at: quiet }), FAKE_NOW)).toEqual({ station: 2, moving: false });
  });
});

describe("anyBeltMoving", () => {
  it("is true only while at least one run's belt moves", () => {
    const working = fakeRunView();
    const halted = fakeRunView({ run_id: "run_09", last_event_at: quiet });
    const queued = fakeRunView({ run_id: "run_10", state: "queued", stage: "queued" });
    expect(anyBeltMoving([queued, halted, working], FAKE_NOW)).toBe(true);
    expect(anyBeltMoving([queued, halted], FAKE_NOW)).toBe(false);
    expect(anyBeltMoving([], FAKE_NOW)).toBe(false);
  });
});
