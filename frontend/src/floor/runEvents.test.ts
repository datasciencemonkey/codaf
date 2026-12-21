import { describe, expect, it } from "vitest";
import { readRunEnd, readRunEvent } from "./runEvents";

// Floorplan S1 (#209, #236): the contract run stream's frames (`/api/floor/runs/{id}/stream`,
// shared/events.schema.json). Text stays text: nothing is parsed as markup.

describe("readRunEvent", () => {
  it("reads the contract's frame as text, and shows anything else exactly as received", () => {
    const frame = JSON.stringify({ seq: 7, at: "2026-12-21T14:02:11Z", kind: "tool_output", text: "<b>12 passed</b>", guardrail: "judge_flagged" });
    expect(readRunEvent(frame, 0)).toEqual({ seq: 7, at: "2026-12-21T14:02:11Z", kind: "tool_output", text: "<b>12 passed</b>", guardrail: "judge_flagged" });
    // A guardrail this build cannot name is not a frame
    const odd = JSON.stringify({ seq: 8, at: "", kind: "line", text: "x", guardrail: "teleported" });
    expect(readRunEvent(odd, 6)).toEqual({ seq: 6, at: "", kind: "line", text: odd, guardrail: null });
    expect(readRunEvent("not json", 6)).toEqual({ seq: 6, at: "", kind: "line", text: "not json", guardrail: null });
  });
});

describe("readRunEnd", () => {
  it("reads run_end's state, null for a run that no longer exists or a state this build does not know", () => {
    expect(readRunEnd(JSON.stringify({ run_id: "r1", state: "in_review" }))).toBe("in_review");
    expect(readRunEnd(JSON.stringify({ run_id: "r1", state: null }))).toBeNull();
    for (const bad of ['{"state":"teleported"}', "[]", "not json"]) expect(readRunEnd(bad)).toBeNull();
  });
});
