import { describe, expect, it } from "vitest";
import { formatRelativeTime, formatTranscriptLine, parseSseTranscript, readEndState } from "./runText";

const NOW = Date.parse("2026-12-16T12:00:00Z");
const minutesAgo = (m: number) => new Date(NOW - m * 60_000).toISOString();

/** HH:MM:SS of a timestamp in the runner's local zone, the way the activity feed prints it. */
const clockOf = (iso: string) => {
  const d = new Date(iso);
  return [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
};

describe("the run's text helpers (#101, moved in #249)", () => {
  it("formats relative times compactly and tolerates bad input", () => {
    expect(formatRelativeTime(minutesAgo(0.2), NOW)).toBe("just now");
    expect(formatRelativeTime(minutesAgo(1), NOW)).toBe("1m ago");
    expect(formatRelativeTime(minutesAgo(59), NOW)).toBe("59m ago");
    expect(formatRelativeTime(minutesAgo(61), NOW)).toBe("1h ago");
    expect(formatRelativeTime(minutesAgo(60 * 49), NOW)).toBe("2d ago");
    // Clock skew: a timestamp slightly in the future still reads as now
    expect(formatRelativeTime(new Date(NOW + 30_000).toISOString(), NOW)).toBe("just now");
    expect(formatRelativeTime("not-a-date", NOW)).toBeNull();
    expect(formatRelativeTime(null, NOW)).toBeNull();
  });

  it("reads text from the event shapes the run stream emits", () => {
    const at = "2026-12-16T09:05:07";
    expect(formatTranscriptLine(JSON.stringify({ type: "result", result: "Done", ts: at }))).toEqual({
      time: clockOf(at),
      type: "result",
      text: "Done",
    });
    expect(formatTranscriptLine(JSON.stringify({ type: "tool", command: "pytest -q" }))).toEqual({
      time: null,
      type: "tool",
      text: "$ pytest -q",
    });
    expect(
      formatTranscriptLine(
        JSON.stringify({
          type: "assistant",
          message: { content: [{ type: "text", text: "Part one" }, { type: "text", text: "two" }] },
        })
      ).text
    ).toBe("Part one two");
    expect(formatTranscriptLine(JSON.stringify({ type: "event", value: [1, 2] })).text).toBe("[1,2]");
    // DB events with an empty data payload keep just the type
    expect(
      formatTranscriptLine(JSON.stringify({ event_id: 9, type: "owner_input_answered", data: {} }))
    ).toEqual({ time: null, type: "owner_input_answered", text: "" });
    // Unknown leftovers are shown compactly rather than dropped
    expect(formatTranscriptLine(JSON.stringify({ type: "tool_use", name: "Bash", id: 3 })).text).toBe(
      '{"name":"Bash","id":3}'
    );
  });

  it("falls back to the raw line for anything that is not a typed JSON object", () => {
    for (const raw of ["plain text", "[1,2,3]", '"just a string"', '{"no_type": true}', "null"]) {
      expect(formatTranscriptLine(raw)).toEqual({ time: null, type: null, text: raw });
    }
  });

  it("parses a buffered SSE body into run_event payloads and the end state", () => {
    const body = [
      ": keepalive",
      "",
      "id: f:1",
      "event: run_event",
      'data: {"type":"assistant","text":"hi"}',
      "",
      "id: 4",
      "event: run_event",
      'data: {"event_id":4,"type":"run_launched","data":{}}',
      "",
      "event: end",
      'data: {"run_id":"r1","state":"failed"}',
      "",
    ].join("\n");
    expect(parseSseTranscript(body)).toEqual({
      lines: ['{"type":"assistant","text":"hi"}', '{"event_id":4,"type":"run_launched","data":{}}'],
      endState: "failed",
    });
    expect(parseSseTranscript("")).toEqual({ lines: [], endState: null });
  });

  it("reads the end state defensively", () => {
    expect(readEndState('{"run_id":"r1","state":"in_review"}')).toBe("in_review");
    for (const bad of ["", "not json", "[]", '{"state":7}', '{"state":""}', "null"]) {
      expect(readEndState(bad)).toBeNull();
    }
  });
});
