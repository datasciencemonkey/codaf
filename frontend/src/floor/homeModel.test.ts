import { describe, expect, it } from "vitest";
import { connectionsSummary } from "./connectionsText";
import { homeConnections, homeCounts } from "./homeModel";

// Home (#271) reads what the Floor reads. Its counts are real or absent, never a made-up zero.

describe("Home's counts", () => {
  const model = { waiting: ["a", "b"], working: [{}, {}, {}], shippedTotal: 9 };

  it("shows the Floor's numbers once read, and none while checking or when a read failed", () => {
    expect(homeCounts({ checking: false, unreadable: false, model })).toEqual({
      state: "ready", needsYou: 2, working: 3, shipped: 9,
    });
    const none = { needsYou: null, working: null, shipped: null };
    expect(homeCounts({ checking: true, unreadable: false, model })).toEqual({ state: "checking", ...none });
    // A failed read wins over a stale one: the last good numbers may no longer be true
    expect(homeCounts({ checking: false, unreadable: true, model })).toEqual({ state: "unknown", ...none });
  });

  it("says each sign-in in words, and can't tell when PartyFact can't be read", () => {
    const view = (background: string, github: string) =>
      ({ databricks: { background: { state: background } }, github: { state: github } }) as never;
    expect(homeConnections(connectionsSummary(view("on", "connected")))).toEqual({
      databricks: "Signed in", github: "Connected",
    });
    expect(homeConnections(connectionsSummary(view("expired", "not_set_up")))).toEqual({
      databricks: "Sign in again", github: "Not set up",
    });
    expect(homeConnections(connectionsSummary(view("off", "disconnected")))).toEqual({
      databricks: "Not signed in", github: "Not connected",
    });
    expect(homeConnections(connectionsSummary(view("on", "connected"), { unreachable: true }))).toEqual({
      databricks: "Can't tell", github: "Can't tell",
    });
  });
});
