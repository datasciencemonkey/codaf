import { act, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FAKE_NOW, fakeRunView } from "../api/fake/runView.fake";
import { Conveyor, SectionBelt } from "./Conveyor";
import { RowGlyph } from "./Row";
import { runRow } from "./rowModel";

// #293: the conveyor animates only while the run is really working. `data-live` is the one
// switch the stylesheet animates on: no attribute, no animation, no frames.

const live = (c: HTMLElement) => c.querySelector(".fp-belt")?.hasAttribute("data-live") ?? false;

function setReducedMotion(reduce: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: reduce && query.includes("prefers-reduced-motion"),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

function setHidden(hidden: boolean) {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete (document as unknown as Record<string, unknown>).visibilityState;
});

describe("Conveyor", () => {
  it("runs only while its belt is moving, and puts the work piece at the run's station", () => {
    setReducedMotion(false);
    const { container, rerender } = render(<Conveyor belt={{ station: 2, moving: true }} agent="claude" />);
    expect(live(container)).toBe(true);
    expect(container.querySelector<SVGElement>(".fp-belt-at")?.style.transform).toBe("translateX(12px)");
    expect(container.querySelectorAll(".fp-belt-roller")).toHaveLength(5);
    expect(container.querySelectorAll(".fp-belt-roller[data-reached]")).toHaveLength(3);
    // Each bay's work piece rides on its own phase, so a list of belts never moves in step
    const phase = () => container.querySelector<SVGElement>(".fp-belt")?.style.getPropertyValue("--belt-phase");
    const first = phase();
    rerender(<Conveyor belt={{ station: 2, moving: true }} agent="claude" offset={7} />);
    expect([first, phase()]).toEqual(["0ms", "-756ms"]);

    // A quiet run keeps its belt, halted
    rerender(<Conveyor belt={{ station: 2, moving: false }} agent="claude" />);
    expect(live(container)).toBe(false);
    expect(container.querySelector(".fp-belt")?.hasAttribute("data-halted")).toBe(true);
  });

  it("is a static frame under reduced motion", () => {
    setReducedMotion(true);
    const { container } = render(<Conveyor belt={{ station: 3, moving: true }} agent="codex" />);
    expect(live(container)).toBe(false);
    expect(container.querySelector(".fp-belt-piece")).toBeTruthy();
  });

  it("stops while the tab is hidden and runs again when it is back", () => {
    setReducedMotion(false);
    const { container } = render(<SectionBelt moving />);
    expect(live(container)).toBe(true);
    setHidden(true);
    expect(live(container)).toBe(false);
    setHidden(false);
    expect(live(container)).toBe(true);
  });
});

describe("a row's status glyph", () => {
  it("draws the conveyor for a working run and the state mark, with its word, for every other", () => {
    setReducedMotion(false);
    const glyph = (over: Parameters<typeof fakeRunView>[0]) => {
      const run = fakeRunView(over);
      const { container } = render(<RowGlyph glyph={runRow(run, "working", { now: FAKE_NOW }).glyph} agent={run.agent} />);
      return {
        belt: container.querySelector(".fp-belt") !== null,
        live: live(container),
        mark: container.querySelector(".fp-mark")?.getAttribute("data-mark") ?? null,
        word: container.textContent,
      };
    };
    // The conveyor is decoration: the row's track says the state in words
    expect(glyph({ state: "running", stage: "working" })).toEqual({ belt: true, live: true, mark: null, word: "" });
    expect(glyph({ state: "queued", stage: "queued" })).toEqual({ belt: false, live: false, mark: "queued", word: "Queued" });
    // Waiting only while something waits on the owner (#260)
    expect(glyph({ state: "needs_human", needs_you: null }).mark).toBe("stopped");
  });
});
