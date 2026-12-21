import { describe, expect, it } from "vitest";
import { readRunEvent } from "./runEvents";

// Floorplan S1 (#209): the run stream's `run_event` payloads as `RunEventView`s, whether a frame
// already has the contract's shape (shared/events.schema.json) or is one of today's
// `codaf.events` rows or `events.jsonl` lines. Text stays text: nothing is parsed as markup.

describe("readRunEvent", () => {
  it("reads the contract's frame and today's rows, as text", () => {
    const frame = JSON.stringify({ seq: 7, at: "2026-12-21T14:02:11Z", kind: "tool_output", text: "<b>12 passed</b>", guardrail: "judge_flagged" });
    expect(readRunEvent(frame, 0)).toEqual({ seq: 7, at: "2026-12-21T14:02:11Z", kind: "tool_output", text: "<b>12 passed</b>", guardrail: "judge_flagged" });

    // A codaf.events row wraps its payload in `data`; a guardrail it cannot name stays null
    const row = JSON.stringify({ event_id: 42, at: "2026-12-21T14:02:14Z", source: "sandbox", type: "tool_call", data: { command: "pytest -q" } });
    expect(readRunEvent(row, 3)).toEqual({ seq: 42, at: "2026-12-21T14:02:14Z", kind: "tool_call", text: "$ pytest -q", guardrail: null });

    // An events.jsonl line has no id: it takes the running position
    const line = JSON.stringify({ type: "tool_output", at: "2026-12-21T14:02:20Z", text: "Cloned" });
    expect(readRunEvent(line, 5)).toMatchObject({ seq: 5, kind: "tool_output", text: "Cloned" });
    // Anything else is shown exactly as received
    expect(readRunEvent("not json", 6)).toEqual({ seq: 6, at: "", kind: "line", text: "not json", guardrail: null });
  });
});
