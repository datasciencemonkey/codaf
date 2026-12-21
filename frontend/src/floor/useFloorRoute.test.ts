import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { floorHash, parseFloorHash } from "./floorRoute";
import { useFloorRoute } from "./useFloorRoute";

// Floorplan spec §2.1: the Floor's paths and query, and the legacy redirect map. Until S9 the
// map applies only under #floor (#floor/settings → #floor/connections); #settings itself still
// opens the old workstation.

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
    expect(parseFloorHash("#floor").canonical).toBe("#floor");
  });

  it("redirects every legacy hash under #floor to its Floor destination (§2.1 table)", () => {
    const table: [string, string, boolean][] = [
      ["#floor/home", "#floor", false],
      ["#floor/launch", "#floor", false],
      ["#floor/tracks", "#floor", false],
      ["#floor/workspace", "#floor", true],
      ["#floor/attention", "#floor", false],
      ["#floor/factories", "#floor", false],
      ["#floor/settings", "#floor/connections", false],
      ["#floor/setup", "#floor/connections", false],
      ["#floor/settings/connections", "#floor/connections", false],
      ["#floor/skills", "#floor/agent", false],
      ["#floor/preferences", "#floor/agent", false],
      ["#floor/settings/preferences", "#floor/agent", false],
      ["#floor/terminal", "#floor", false],
      ["#floor/no-such-view", "#floor", false],
      ["#floor/settings?fake=firstRun", "#floor/connections?fake=firstRun", false],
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
    window.history.replaceState(null, "", "#floor/settings");
    const { result } = renderHook(() => useFloorRoute());
    expect(window.location.hash).toBe("#floor/connections");
    expect(result.current.overlay).toBe("connections");

    act(() => result.current.navigate({ overlay: null, group: "repo" }));
    expect(window.location.hash).toBe("#floor?group=repo");
    expect(result.current).toMatchObject({ overlay: null, group: "repo" });
    expect(window.localStorage.getItem("pf-floor-group")).toBe("repo");
  });
});
