import { describe, expect, it } from "vitest";
import { judgeLine, sandboxesLine } from "./agentSheetText";

// #278, #269: the Agent sheet's install readout in plain words (the Launch page's old copy,
// project-knowhow/launch-readout-163.md). A failed call never proves the feature is off.

const NOW = Date.parse("2026-12-21T14:00:00Z");
const at = (msAgo: number) => new Date(NOW - msAgo).toISOString();

describe("the install readout", () => {
  it.each([
    [{ state: "reachable", checked_at: at(120_000), error: null }, "Reachable · checked 2m ago"],
    [{ state: "unreachable", checked_at: at(5_000), error: "PermissionDenied" }, "Not reachable (PermissionDenied) · checked 5s ago"],
    [{ state: "unreachable", checked_at: at(5_000), error: "TimeoutError" }, "Not reachable (timed out) · checked 5s ago"],
    [{ state: "needs_sign_in", checked_at: null, error: null }, "Checked once you sign in with a code"],
    [null, "Unknown: PartyFact couldn't check"],
  ] as const)("says whether Sandboxes answer: %j", (sandboxes, line) => {
    expect(sandboxesLine(sandboxes, NOW)).toBe(line);
  });

  it("names the judge's warehouse, or that each Sandbox finds one, with the bands it enforces", () => {
    expect(judgeLine({ warehouse_id: "abc123", block_threshold: 0.9, flag_threshold: 0.8 })).toBe(
      "Warehouse abc123 · blocks at 0.9 and above, flags from 0.8"
    );
    expect(judgeLine(null)).toBe("Not set up on this install");
  });
});
