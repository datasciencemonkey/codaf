import { describe, expect, it } from "vitest";
import { fakeRunView } from "../api/fake/runView.fake";
import { runToCellModel } from "./runToCellModel";

// Floorplan S8 (#227), spec §4.3: one run's state mapped onto the Cell's rings. Both renderers
// draw this model (the S1 SVG CellGlyph and the live WebGL scene), so the mapping lives here once.

describe("runToCellModel", () => {
  it("reaches the core when queued, ring 1 with a Sandbox, rings 2-4 while working, ring 5 publishing, the band once shipped", () => {
    const progress = (over: Parameters<typeof fakeRunView>[0]) => runToCellModel(fakeRunView(over)).progress;
    expect(progress({ state: "queued", stage: "queued" })).toBe(0);
    expect(progress({ state: "dispatched", stage: "sandbox" })).toBe(1);
    // Working advances with events on a bounded scale: 40 events reach ring 4, and no further
    expect(progress({ stage: "working", event_count: 0 })).toBe(2);
    expect(progress({ stage: "working", event_count: 10 })).toBe(2.5);
    expect(progress({ stage: "working", event_count: 400 })).toBe(4);
    expect(progress({ state: "publishing", stage: "publishing" })).toBe(5);
    expect(progress({ state: "done", stage: "shipped" })).toBe(6);
  });

  it("marks what the guardrails stopped, a wait, a landing or a stop, and says it all in words", () => {
    const guarded = runToCellModel(
      fakeRunView({
        agent: "codex",
        state: "awaiting_input",
        needs_you: { reason: "approval", approval_ids: ["command:1"] },
        guardrails: { hook_denials_total: 1, judge_blocked_total: 2, judge_flagged_total: 1, hook_denials: [], judge_flags: [] },
      }),
    );
    expect(guarded).toMatchObject({
      agent: "codex",
      started: true,
      waiting: true,
      guards: { hook: true, judgeBlocked: true, judgeFlagged: true },
      block: null,
      finished: false,
    });
    expect(guarded.description).toBe(
      "Codex run at Working. 1 command blocked · 2 pieces of content blocked · 1 piece of content flagged, not blocked. Waiting for you.",
    );

    const shipped = runToCellModel(fakeRunView({ state: "in_review", stage: "shipped", pr: { url: "https://github.com/a/b/pull/7", number: 7, state: null } }));
    expect([shipped.block, shipped.finished, shipped.description]).toEqual(["landed", true, "Claude Code run at Shipped. Pull request #7 landed."]);
    const stopped = runToCellModel(fakeRunView({ state: "failed", stage: "working" }));
    expect([stopped.block, stopped.finished, stopped.description]).toEqual(["stopped", true, "Claude Code run stopped at Working."]);
    // Queued: nothing has started, so the core is still only an outline
    expect(runToCellModel(fakeRunView({ state: "queued", stage: "queued" })).started).toBe(false);
    // Held for GitHub (#258): it waits, on GitHub rather than on a decision of the owner's
    const held = runToCellModel(fakeRunView({ state: "queued", stage: "queued", needs_you: { reason: "connect_github", approval_ids: [] } }));
    expect([held.waiting, held.description]).toEqual([true, "Claude Code run at Queued. Waiting for GitHub."]);
  });
});
