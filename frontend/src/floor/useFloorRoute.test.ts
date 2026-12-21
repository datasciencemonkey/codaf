import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { floorHash, parseFloorHash } from "./floorRoute";
import { useFloorRoute } from "./useFloorRoute";

// Floorplan spec §2.1: the Floor's paths and query, and the legacy redirect map. Since S9 (#249)
// every URL opens the Floor, so the map applies to bare hashes (#settings → #floor/connections)
// as it did under #floor (#floor/settings).

describe("the Floor's hash", () => {
  it("reads paths and the query, and writes them back the same way", () => {
    const parsed = parseFloorHash("#floor/run/run_05conn?repo=acme%2Fconnector&group=repo&fake=needsApproval");
    expect(parsed.route).toEqual({
      focusedRunId: "run_05conn",
      overlay: null,
      repoFilter: "acme/connector",
      group: "repo",
      fake: "needsApproval",
    });
    expect(parsed.canonical).toBe("#floor/run/run_05conn?repo=acme%2Fconnector&group=repo&fake=needsApproval");
    expect(floorHash(parsed.route)).toBe(parsed.canonical);
    expect(parseFloorHash("#floor/agent").route.overlay).toBe("agent");
    // The Guardrails sheet, alone or for one run's counts (S6)
    expect(parseFloorHash("#floor/guardrails").route).toEqual({ ...parseFloorHash("#floor").route, overlay: "guardrails" });
    const forRun = parseFloorHash("#floor/guardrails/run_05conn?fake=needsApproval");
    expect(forRun.route).toMatchObject({ overlay: "guardrails", guardrailsRunId: "run_05conn", focusedRunId: null });
    expect(forRun.canonical).toBe("#floor/guardrails/run_05conn?fake=needsApproval");
    expect(floorHash({ ...forRun.route, overlay: "agent" })).toBe("#floor/agent?fake=needsApproval");
    expect(parseFloorHash("#floor").canonical).toBe("#floor");
  });

  it("redirects every legacy hash, bare or under #floor, to its Floor destination (§2.1 table)", () => {
    const table: [string, string, boolean][] = [
      ["", "#floor", false],
      ["#", "#floor", false],
      ["#home", "#floor", false],
      ["#launch", "#floor", false],
      ["#tracks", "#floor", false],
      ["#workspace", "#floor", true],
      ["#attention", "#floor", false],
      ["#factories", "#floor", false],
      ["#/factories", "#floor", false],
      ["#settings", "#floor/connections", false],
      ["#setup", "#floor/connections", false],
      ["#settings/connections", "#floor/connections", false],
      ["#skills", "#floor/agent", false],
      ["#preferences", "#floor/agent", false],
      ["#settings/preferences", "#floor/agent", false],
      ["#terminal", "#floor", false],
      ["#no-such-view", "#floor", false],
      ["#floor/settings", "#floor/connections", false],
      ["#floor/workspace", "#floor", true],
      ["#floor/settings?fake=firstRun", "#floor/connections?fake=firstRun", false],
      // A malformed run id opens the plain Floor; it must never throw out of the route
      ["#floor/run/%E0", "#floor", false],
    ];
    for (const [hash, canonical, agentDock] of table) {
      const parsed = parseFloorHash(hash);
      expect([parsed.canonical, parsed.agentDock], hash).toEqual([canonical, agentDock]);
    }
  });
});

describe("useFloorRoute", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("replaces a legacy hash, navigates by patch, and remembers the grouping", () => {
    window.history.replaceState(null, "", "#floor/workspace");
    const { result } = renderHook(() => useFloorRoute());
    // The old Chat's hash asked for the docked agent; the replace keeps that request
    expect(window.location.hash).toBe("#floor");
    expect(result.current.agentDock).toBe(true);

    act(() => result.current.navigate({ focusedRunId: "run_05", group: "repo" }));
    expect(window.location.hash).toBe("#floor/run/run_05?group=repo");
    expect(window.localStorage.getItem("pf-floor-group")).toBe("repo");
    // An overlay opens from a focused run, replacing it
    act(() => result.current.navigate({ overlay: "connections" }));
    expect(window.location.hash).toBe("#floor/connections?group=repo");
    expect(result.current).toMatchObject({ overlay: "connections", focusedRunId: null, group: "repo" });
  });
});
