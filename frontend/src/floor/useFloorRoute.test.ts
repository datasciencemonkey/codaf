import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { floorHash, parseFloorHash } from "./floorRoute";
import { useFloorRoute } from "./useFloorRoute";

// Floorplan spec §2.1: the Floor's paths and query, and the legacy redirect map. Since S9 (#249)
// the map applies to bare hashes (#settings → #floor/connections) as it does under #floor
// (#floor/settings). Since #301 the bare URL opens Home, and so does every bare hash that went
// to the default (the retired Launch, the old Home's anchors, anything unknown).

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
    // The validation view (#378): the Agent sheet is its one overlay, and only the fake is kept
    expect(parseFloorHash("#validations").route).toMatchObject({ validations: true, overlay: null });
    expect(parseFloorHash("#validations/agent?fake=firstRun&repo=a%2Fb").canonical).toBe("#validations/agent?fake=firstRun");
    // One validation (#379), the sheet over it, and a new one filled in from a link
    expect(parseFloorHash("#validations/v%201").route).toMatchObject({ validation: "v 1", overlay: null });
    expect(parseFloorHash("#validations/v1/agent").route).toMatchObject({ validation: "v1", overlay: "agent" });
    expect(parseFloorHash("#validations/new?product=Acme%20Sync&type=mcpm").route.draft).toEqual({ product: "Acme Sync", type: "mcpm" });
    for (const hash of ["#validations/v%201", "#validations/v1/agent", "#validations/new?product=Acme+Sync&type=mcpm"]) {
      expect(parseFloorHash(hash).canonical).toBe(hash);
    }
    // A broken id or a deeper path is the list, and an open one's query is not kept
    expect(parseFloorHash("#validations/%E0").canonical).toBe("#validations");
    expect(parseFloorHash("#validations/v1/x/y").canonical).toBe("#validations");
    expect(parseFloorHash("#validations/v1?product=x").canonical).toBe("#validations/v1");
  });

  it("redirects every legacy hash, bare or under #floor, to its destination (§2.1 table)", () => {
    const table: [string, string, boolean][] = [
      // The default is Home (#301): the bare URL, and every bare hash that went to the default
      ["", "#home", false],
      ["#", "#home", false],
      ["#?fake=firstRun", "#home?fake=firstRun", false],
      ["#launch", "#home", false],
      ["#tracks", "#home", false],
      ["#no-such-view", "#home", false],
      // A name on Object.prototype is unknown too, not a table row
      ["#constructor", "#home", false],
      // A filter or a grouping is about the runs: it stays on the Floor (#271)
      ["#?repo=acme%2Fconnector", "#floor?repo=acme%2Fconnector", false],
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
      // Under #floor nothing changed: the old defaults stay on the Floor
      ["#floor/launch", "#floor", false],
      ["#floor/no-such-view", "#floor", false],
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

describe("Home's hash (#271)", () => {
  it("opens Home at #home and keeps the query; a run is focused on the Floor", () => {
    const home = parseFloorHash("#home?fake=prShipped");
    expect(home.route).toMatchObject({ home: true, focusedRunId: null, overlay: null, fake: "prShipped" });
    expect(home.canonical).toBe("#home?fake=prShipped");
    // Home's overlays are the Floor's, over Home
    expect(parseFloorHash("#home/connections").canonical).toBe("#home/connections");
    // A run is only ever focused on the Floor
    expect(parseFloorHash("#home/run/run_05").canonical).toBe("#floor/run/run_05");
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

  it("goes Home and back, and shows runs on the Floor whatever page asks (#271)", () => {
    window.history.replaceState(null, "", "#floor/run/run_05?fake=prShipped");
    const { result } = renderHook(() => useFloorRoute());
    // Home leaves the focused run behind and keeps the fake
    act(() => result.current.navigate({ home: true }));
    expect(window.location.hash).toBe("#home?fake=prShipped");
    act(() => result.current.navigate({ overlay: "agent" }));
    expect(window.location.hash).toBe("#home/agent?fake=prShipped");
    // Filtering, grouping or focusing a run is about the runs: it opens the Floor
    act(() => result.current.navigate({ overlay: null, repoFilter: "acme/connector" }));
    expect(window.location.hash).toBe("#floor?repo=acme%2Fconnector&fake=prShipped");
    act(() => result.current.navigate({ home: true }));
    act(() => result.current.navigate({ focusedRunId: "run_07" }));
    expect(window.location.hash).toBe("#floor/run/run_07?repo=acme%2Fconnector&fake=prShipped");
  });

  it("opens the Archive page in place of the Floor, and leaves it for a run or an overlay (#266)", () => {
    window.history.replaceState(null, "", "#floor/run/run_05?fake=archive");
    const { result } = renderHook(() => useFloorRoute());

    act(() => result.current.navigate({ archive: true }));
    expect(window.location.hash).toBe("#floor/archive?fake=archive");
    expect(result.current).toMatchObject({ archive: true, focusedRunId: null, overlay: null });
    expect(parseFloorHash(window.location.hash).canonical).toBe(window.location.hash);
    act(() => result.current.navigate({ overlay: "agent" }));
    expect(window.location.hash).toBe("#floor/agent?fake=archive");
    act(() => result.current.navigate({ archive: true }));
    act(() => result.current.navigate({ archive: undefined }));
    expect(window.location.hash).toBe("#floor?fake=archive");
  });
});
