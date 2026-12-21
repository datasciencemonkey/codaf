import { act, render } from "@testing-library/react";
import { useRef } from "react";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { SPAWN_OUTLINE_MS } from "../motion/floorMotion";
import { getGsap, loadGsap } from "../motion/gsapMotion";
import { FloorMotion } from "./FloorMotion";

// Floorplan spec §4 (#228). The motion pass reads the Floor column either side of each commit and
// plays what changed. jsdom has no layout, so each block's rect comes from `layout` below; what
// the motion looks like is captured in real Chrome.

let reduce = false;

/** A tiny layout of the column below, read from the DOM as it is: [top, height] in px. */
function layout(el: HTMLElement): [number, number] {
  const card = document.querySelector<HTMLElement>('[data-flip="card:proposal:3"]');
  const cardH = card?.dataset.flipKind === "receipt" ? 44 : 200;
  const bay = document.querySelector('[data-flip="run:run_new"]') !== null;
  const working = 100 + cardH + 32;
  switch (el.dataset.flip) {
    case "card:proposal:3":
      return [100, cardH];
    case "section:working":
      return [working, bay ? 120 : 40];
    case "run:run_new":
      return [working + 32, 80];
    default:
      return [0, 0];
  }
}

beforeAll(async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: reduce && query.includes("prefers-reduced-motion"),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const [y, h] = layout(this);
    return { x: 0, y, top: y, left: 0, right: 720, bottom: y + h, width: 720, height: h, toJSON: () => ({}) } as DOMRect;
  });
  await loadGsap();
});

afterAll(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

afterEach(() => {
  reduce = false;
  vi.useRealTimers();
});

/**
 * The column: a proposal card that is decided (step 1), then its run's bay arriving (step 2).
 * `sheet`: a focused run open as a phone's full-screen sheet (position: fixed) in Working.
 */
function Column({ step, sheet = false }: { step: 0 | 1 | 2; sheet?: boolean }) {
  const anchor = useRef<HTMLParagraphElement | null>(null);
  return (
    <main className="fp-floor">
      <ul>
        {step === 0 ? (
          <li data-flip="card:proposal:3" data-flip-kind="card">
            Approve this run?
          </li>
        ) : (
          <li data-flip="card:proposal:3" data-flip-kind="receipt" data-verb="approved" data-launched="run_new">
            Approved
          </li>
        )}
      </ul>
      <section data-flip="section:working" data-flip-kind="section">
        {sheet && (
          <div data-flip="run:run_08" data-flip-kind="bay" data-focused style={{ position: "fixed" }}>
            08 check the User-Agent
          </div>
        )}
        {step === 2 && (
          <div data-flip="run:run_new" data-flip-kind="bay">
            11 acme/share
          </div>
        )}
      </section>
      <p ref={anchor} />
      <FloorMotion anchor={anchor} view="" />
    </main>
  );
}

const styled = (key: string) => document.querySelector<HTMLElement>(`[data-flip="${key}"]`)!.getAttribute("style") ?? "";
const ghosts = () => document.querySelectorAll(".fp-flip-ghost").length;
const landAll = () => act(() => getGsap()!.globalTimeline.getChildren(false, true, true).forEach((t) => t.progress(1)));

describe("FloorMotion", () => {
  it("collapses a decided card into its receipt, then flies its run's bay in from the card, and settles", () => {
    const view = render(<Column step={0} />);

    // The approve lands: the receipt snaps, the card's frame closes on it, Working slides up
    view.rerender(<Column step={1} />);
    expect(styled("card:proposal:3")).toContain("scale(0.97");
    expect(styled("section:working")).toContain("translate(0px, 156px)");
    expect(ghosts()).toBe(1);

    // The refresh lands mid-collapse: the bay arrives from where the card was, the collapse goes on
    view.rerender(<Column step={2} />);
    expect(ghosts()).toBe(2);
    expect(styled("run:run_new")).toContain("inset(0px 0px 100% 0px)");
    expect(styled("card:proposal:3")).toContain("scale(");

    // At rest: nothing left in flight, no inline style, no ghost
    landAll();
    expect(getGsap()!.globalTimeline.getChildren(true, true, true).filter((t) => t.isActive())).toEqual([]);
    expect(["card:proposal:3", "section:working", "run:run_new"].map(styled)).toEqual(["", "", ""]);
    expect(ghosts()).toBe(0);
  });

  it("moves nothing behind a phone's full-screen focused run, whose sheet a moving section would trap", () => {
    const view = render(<Column step={0} sheet />);
    view.rerender(<Column step={1} sheet />);
    expect(["card:proposal:3", "section:working", "run:run_08"].map(styled)).toEqual(["", "", "position: fixed;"]);
    expect(ghosts()).toBe(0);
  });

  it("moves nothing under reduced motion, and keeps the spawned bay's outline for a second", () => {
    reduce = true;
    vi.useFakeTimers();
    const view = render(<Column step={0} />);
    view.rerender(<Column step={1} />);
    view.rerender(<Column step={2} />);

    expect(["card:proposal:3", "section:working", "run:run_new"].map(styled)).toEqual(["", "", ""]);
    expect(ghosts()).toBe(0);
    const bay = document.querySelector('[data-flip="run:run_new"]')!;
    expect(bay.hasAttribute("data-spawned")).toBe(true);
    act(() => vi.advanceTimersByTime(SPAWN_OUTLINE_MS));
    expect(bay.hasAttribute("data-spawned")).toBe(false);
  });
});
