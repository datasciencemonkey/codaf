import { describe, expect, it } from "vitest";
import { formatRelativeTime } from "./runText";

const NOW = Date.parse("2026-12-16T12:00:00Z");
const minutesAgo = (m: number) => new Date(NOW - m * 60_000).toISOString();

describe("formatRelativeTime (#101, moved in #249)", () => {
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
});
