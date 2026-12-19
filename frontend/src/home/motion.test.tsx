import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EventDisplaySvg } from "./eventDisplay/EventDisplaySvg";
import { ILLUSTRATIVE_EVENT } from "./eventDisplay/model";

// Design spec §9. The motion runtime is GSAP's lazy chunk (motion/gsapMotion.ts); jsdom has
// requestAnimationFrame, so stubbing matchMedia is enough for GSAP to run here. What the motion
// looks like is checked in real Chrome (tests/test_e2e_home_shell_147.py).

type Motion = typeof import("./motion");

let reduce = false;

function stubMatchMedia(): void {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.includes("reduced-motion") ? reduce : query.includes("min-width"),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

/** A fresh module graph, so GSAP's lazy runtime and the one-shot flags never leak between cases. */
async function freshMotion(): Promise<Motion> {
  vi.resetModules();
  return import("./motion");
}

const PATH_LENGTH = 400;

beforeEach(() => {
  reduce = false;
  // jsdom draws nothing, so it has no path lengths
  (SVGElement.prototype as unknown as { getTotalLength: () => number }).getTotalLength = () =>
    PATH_LENGTH;
});

afterEach(() => {
  delete (SVGElement.prototype as unknown as { getTotalLength?: unknown }).getTotalLength;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

describe("the one curve (§9)", () => {
  it("is CSS's cubic-bezier(0.16, 1, 0.3, 1)", async () => {
    const { PF_EASE } = await freshMotion();
    expect(PF_EASE(0)).toBe(0);
    expect(PF_EASE(1)).toBe(1);
    // Values from an independent bisection of the same Bézier
    for (const [x, y] of [
      [0.1, 0.49439],
      [0.25, 0.82562],
      [0.5, 0.97178],
      [0.75, 0.99768],
    ]) {
      expect(PF_EASE(x)).toBeCloseTo(y, 4);
    }
  });
});

describe("the collision sequence (§9)", () => {
  it("draws each mark out from 250 ms, one every 70 ms over 900 ms, then lands it 1 s after its start", async () => {
    stubMatchMedia();
    const motion = await freshMotion();
    const { loadGsap } = await import("../motion/gsapMotion");
    const gsap = (await loadGsap())!;
    const { container } = render(<EventDisplaySvg model={ILLUSTRATIVE_EVENT} />);
    const groups = [...container.querySelectorAll<SVGGElement>("[data-mark]")];
    const tl = motion.collisionTimeline(gsap, groups).pause();
    const at = (seconds: number) => {
      tl.time(seconds);
      return groups.map((g) => [Number(g.dataset.draw), Number(g.dataset.land)]);
    };

    // Runs first, then the two stopped actions, in model order (as the reference staggers them)
    expect(groups.map((g) => g.dataset.mark)).toEqual([
      "run-1",
      "run-2",
      "run-3",
      "run-4",
      "run-5",
      "stop-a",
      "stop-b",
    ]);
    expect(at(0.25).every(([draw, land]) => draw === 0 && land === 0)).toBe(true);
    // 450 ms into run 1's draw; stop B (the seventh) starts at 250 + 6 × 70 = 670 ms
    const mid = at(0.7);
    expect(mid[0][0]).toBeCloseTo(motion.PF_EASE(0.45 / 0.9), 3);
    expect(mid[6][0]).toBeCloseTo(motion.PF_EASE(0.03 / 0.9), 3);
    expect(mid.every(([, land]) => land === 0)).toBe(true);
    // The SVG run is drawn on with a dash offset of the same fraction
    const run1 = groups[0].querySelector<SVGPathElement>(".pf-det-run")!;
    expect(parseFloat(run1.style.strokeDashoffset)).toBeCloseTo(
      (PATH_LENGTH + 1) * (1 - mid[0][0]),
      1,
    );
    // Run 1's block lands 1 s after its start, in 250 ms with no movement (linear opacity)
    expect(at(1.25 + 0.125)[0][1]).toBeCloseTo(0.5, 3);
    expect(groups[0].querySelector<SVGElement>(".pf-det-hit")!.style.fillOpacity).toBe("0.5");
    // Stop B's bars land last: 670 + 1000 + 250 ms ≈ 1.92 s, and then everything is still
    expect(tl.duration()).toBeCloseTo(1.92, 5);
  });

  it("plays once on Home, hiding the runs before first paint, and clears every inline style at the end", async () => {
    stubMatchMedia();
    vi.resetModules();
    const { Home } = await import("./Home");
    const { loadGsap } = await import("../motion/gsapMotion");
    const { container, unmount } = render(<Home />);
    const stage = container.querySelector<HTMLElement>(".pf-stage-detector")!;
    const groups = [...stage.querySelectorAll<SVGGElement>("[data-mark]")];

    // Hidden in the layout effect, so the first paint never shows the finished picture
    expect(stage.dataset.collision).toBe("playing");
    expect(groups.every((g) => g.dataset.draw === "0" && g.dataset.land === "0")).toBe(true);

    const gsap = (await loadGsap())!;
    await Promise.resolve();
    gsap.globalTimeline.getChildren(false, false, true).forEach((tl) => tl.progress(1));
    expect(stage.dataset.collision).toBeUndefined();
    for (const g of groups) {
      expect(g.dataset.draw).toBeUndefined();
      for (const el of g.querySelectorAll<SVGElement>("*")) expect(el.getAttribute("style") ?? "").toBe("");
    }
    unmount();

    // Never again in the session
    const again = render(<Home />);
    expect(again.container.querySelector(".pf-stage-detector")!.hasAttribute("data-collision")).toBe(
      false,
    );
    expect(again.container.querySelector("[data-draw]")).toBeNull();
  });

  it("shows the finished picture if GSAP's chunk has not arrived within 1.5 s", async () => {
    stubMatchMedia();
    vi.resetModules();
    vi.doMock("../motion/gsapMotion", async (importOriginal) => ({
      ...(await importOriginal<typeof import("../motion/gsapMotion")>()),
      loadGsap: () => new Promise(() => undefined),
    }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      const { Home } = await import("./Home");
      const { container } = render(<Home />);
      const stage = container.querySelector<HTMLElement>(".pf-stage-detector")!;
      expect(stage.dataset.collision).toBe("playing");
      vi.advanceTimersByTime(1500);
      expect(stage.hasAttribute("data-collision")).toBe(false);
      expect(container.querySelector("[data-draw]")).toBeNull();
    } finally {
      vi.useRealTimers();
      vi.doUnmock("../motion/gsapMotion");
    }
  });

  it("shows the finished picture at once under reduced motion", async () => {
    reduce = true;
    stubMatchMedia();
    vi.resetModules();
    const { Home } = await import("./Home");
    const { container } = render(<Home />);
    expect(container.querySelector(".pf-stage-detector")!.hasAttribute("data-collision")).toBe(false);
    expect(container.querySelector("[data-draw], [style]")).toBeNull();
  });
});

describe("Home → Launch (§9)", () => {
  it.each([
    ["a view transition from the stage", { vt: true, reduce: false, stage: true }, "view-transition"],
    ["a copy fade where view transitions do not exist", { vt: false, reduce: false, stage: true }, "fade"],
    ["a copy fade from the close section", { vt: true, reduce: false, stage: false }, "fade"],
    ["an instant switch under reduced motion", { vt: true, reduce: true, stage: true }, null],
  ] as const)("goes to Launch with %s", async (_, given, arrival) => {
    reduce = given.reduce;
    stubMatchMedia();
    const motion = await freshMotion();
    const started = vi.fn((update: () => Promise<void>) => void update());
    if (given.vt) Object.assign(document, { startViewTransition: started });
    const go = vi.fn(() => {
      window.location.hash = "#launch";
    });

    motion.launchFromHome(go, given.stage);

    expect(go).toHaveBeenCalledTimes(1);
    expect(started).toHaveBeenCalledTimes(arrival === "view-transition" ? 1 : 0);
    expect(motion.peekArrival()).toBe(arrival);
    delete (document as { startViewTransition?: unknown }).startViewTransition;
  });
});
