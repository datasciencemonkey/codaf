import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type MotionModule = typeof import("./gsapMotion");

function stubMatchMedia(reduce: boolean): void {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: reduce && query.includes("prefers-reduced-motion"),
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  }));
}

/** Each test gets a fresh module so the lazily loaded GSAP runtime never leaks between cases. */
async function freshMotion(): Promise<MotionModule> {
  vi.resetModules();
  return import("./gsapMotion");
}

function buildView(): HTMLElement {
  const view = document.createElement("section");
  view.innerHTML = "<div>head</div><article>one</article><article>two</article>";
  document.body.appendChild(view);
  return view;
}

const TWEENABLE = new Set(["opacity", "x", "y", "scale"]);
const CONTROL = new Set([
  "duration",
  "ease",
  "stagger",
  "delay",
  "clearProps",
  "onComplete",
  "overwrite",
]);

describe("gsapMotion", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("stays completely inert where there is no motion runtime (plain jsdom)", async () => {
    const motion = await freshMotion();
    const view = buildView();
    const build = vi.fn();

    expect(motion.hasMotionRuntime()).toBe(false);
    expect(await motion.loadGsap()).toBeNull();
    expect(motion.getGsap()).toBeNull();
    expect(motion.motionEnabled()).toBe(false);
    expect(motion.createMotionScope(() => view).play(build)).toBe(false);
    expect(build).not.toHaveBeenCalled();
    expect(view.innerHTML).not.toContain("style");
  });

  it("lazy-loads GSAP and plays a view reveal inside a revertible gsap.context()", async () => {
    stubMatchMedia(false);
    // A frozen clock: GSAP's ticker has not dispatched a frame when the first reveal starts. That
    // is the timing this test used to hit at random under load (GSAP then defers the from-state)
    const now = Date.now();
    vi.spyOn(Date, "now").mockReturnValue(now);
    const motion = await freshMotion();
    const gsap = await motion.loadGsap();
    const view = buildView();
    const blocks = Array.from(view.children) as HTMLElement[];

    expect(gsap).not.toBeNull();
    expect(motion.motionEnabled()).toBe(true);

    const scope = motion.createMotionScope(() => view);
    expect(scope.play((g) => motion.revealView(g, view))).toBe(true);
    // Entrance starts hidden, but only through inline opacity/transform
    expect(blocks.every((b) => b.style.opacity === "0")).toBe(true);
    expect(blocks.every((b) => b.style.transform !== "")).toBe(true);

    // Landing the tween clears every inline style it wrote
    gsap!.getTweensOf(blocks).forEach((t) => t.progress(1));
    expect(blocks.every((b) => b.getAttribute("style") === null || b.getAttribute("style") === "")).toBe(
      true
    );

    // An interrupted choreography is reverted, never left half-faded
    scope.play((g) => motion.revealView(g, view));
    expect(blocks[0].style.opacity).toBe("0");
    scope.dispose();
    expect(blocks.every((b) => b.style.opacity === "" && b.style.transform === "")).toBe(true);
    expect(gsap!.getTweensOf(blocks)).toHaveLength(0);

    // Starting a new choreography on the scope first reverts the one still in flight
    const interrupted = vi.fn();
    scope.play((g) => g.to(blocks[0], { opacity: 0.5, duration: 1, onComplete: interrupted }));
    scope.play((g) => motion.revealNotice(g, blocks[1]));
    expect(gsap!.getTweensOf(blocks[0])).toHaveLength(0);
    expect(blocks[0].style.opacity).toBe("");
    gsap!.getTweensOf(blocks).forEach((t) => t.progress(1));
    expect(interrupted).not.toHaveBeenCalled();
  });

  it("tweens transform and opacity only, across every recipe", async () => {
    stubMatchMedia(false);
    const motion = await freshMotion();
    const gsap = (await motion.loadGsap())!;
    // GSAP annotates the vars objects it is handed, so snapshot them at call time
    const seen: Record<string, unknown>[] = [];
    const record = (vars: object) => seen.push({ ...(vars as Record<string, unknown>) });
    const fromTo = gsap.fromTo.bind(gsap);
    const to = gsap.to.bind(gsap);
    vi.spyOn(gsap, "fromTo").mockImplementation(((
      targets: gsap.TweenTarget,
      fromVars: gsap.TweenVars,
      toVars: gsap.TweenVars
    ) => {
      record(fromVars);
      record(toVars);
      return fromTo(targets, fromVars, toVars);
    }) as typeof gsap.fromTo);
    vi.spyOn(gsap, "to").mockImplementation(((targets: gsap.TweenTarget, vars: gsap.TweenVars) => {
      record(vars);
      return to(targets, vars);
    }) as typeof gsap.to);
    const view = buildView();
    const [backdrop, panel, dot] = Array.from(view.children);

    motion.createMotionScope(() => view).play((g) => {
      motion.revealView(g, view, dot);
      motion.revealOverlay(g, backdrop, panel, [dot]);
      motion.dismissOverlay(g, backdrop, panel, () => undefined);
      motion.revealNotice(g, panel);
      motion.pulseStatus(g, dot);
    });
    motion.placeIndicator(panel as HTMLElement, { x: 4, y: 40, width: 200, height: 34 }, true);

    expect(seen.length).toBeGreaterThan(12);
    for (const vars of seen) {
      for (const key of Object.keys(vars)) {
        expect(TWEENABLE.has(key) || CONTROL.has(key), `unexpected tween property "${key}"`).toBe(true);
      }
      if (typeof vars.duration === "number") expect(vars.duration).toBeLessThanOrEqual(0.45);
    }
  });

  it("is disabled cleanly under prefers-reduced-motion: reduce", async () => {
    stubMatchMedia(true);
    const motion = await freshMotion();
    const gsap = (await motion.loadGsap())!;
    const view = buildView();
    const pill = view.children[0] as HTMLElement;
    const build = vi.fn();

    expect(motion.prefersReducedMotion()).toBe(true);
    expect(motion.motionEnabled()).toBe(false);
    expect(motion.createMotionScope(() => view).play(build)).toBe(false);
    expect(build).not.toHaveBeenCalled();

    // The nav pill still lands on its target — instantly, with no tween
    motion.placeIndicator(pill, { x: 0, y: 76, width: 216, height: 34 }, true);
    expect(gsap.isTweening(pill)).toBe(false);
    expect(pill.style.width).toBe("216px");
    expect(pill.style.transform).toContain("76px");
  });

  it("places the nav pill directly before GSAP has loaded", async () => {
    stubMatchMedia(false);
    const motion = await freshMotion();
    const pill = buildView().children[0] as HTMLElement;

    motion.placeIndicator(pill, { x: 0, y: 38, width: 216, height: 34 }, true);

    expect(motion.getGsap()).toBeNull();
    expect(pill.style.transform).toBe("translate3d(0px, 38px, 0)");
    expect(pill.style.height).toBe("34px");
  });
});
