import { describe, expect, it } from "vitest";
import { HOME_SECTIONS, resolvePageRoute } from "./routes";

// Design spec §5: the bare URL and #home open Home, #launch opens Launch, and every hash the
// workstation already understands keeps opening the workstation exactly as before.

describe("resolvePageRoute", () => {
  it("opens Home on the bare URL (O-1) and on #home", () => {
    for (const hash of ["", "#", "#home", "#/home", "#/"]) {
      expect(resolvePageRoute(hash), hash).toBe("home");
    }
  });

  it("opens Launch on #launch", () => {
    expect(resolvePageRoute("#launch")).toBe("launch");
    expect(resolvePageRoute("#/launch")).toBe("launch");
  });

  it("keeps every existing workstation hash in the workstation", () => {
    for (const hash of [
      "#attention",
      "#workspace",
      "#factories",
      "#terminal",
      "#settings",
      "#preferences",
      "#setup",
      "#settings/preferences",
      "#settings/connections",
      "#/terminal",
      "#/attention",
    ]) {
      expect(resolvePageRoute(hash), hash).toBe("workstation");
    }
  });

  it("opens the Floor preview on #floor and its paths and queries only (Floorplan §2.1)", () => {
    for (const hash of ["#floor", "#/floor", "#floor/run/run_05", "#floor/agent", "#floor?fake=firstRun"]) {
      expect(resolvePageRoute(hash), hash).toBe("floor");
    }
    expect(resolvePageRoute("#flooring")).toBe("workstation");
  });

  it("keeps unknown hashes on the workstation's existing fallback", () => {
    // Before Home existed an unknown hash opened the Attention Queue; that stays true
    expect(resolvePageRoute("#bogus")).toBe("workstation");
  });

  it("keeps Home's in-page section links on Home", () => {
    expect(HOME_SECTIONS).toEqual(["run", "layers", "back", "tracks", "before"]);
    for (const id of HOME_SECTIONS) {
      expect(resolvePageRoute(`#${id}`), id).toBe("home");
    }
  });
});
