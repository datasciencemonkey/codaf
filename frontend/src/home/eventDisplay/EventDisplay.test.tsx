import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EventDisplay } from "./EventDisplay";
import type { EventSceneHandle, EventSceneOptions } from "./eventScene";
import { EMPTY_EVENT, ILLUSTRATIVE_EVENT, describeEvent } from "./model";

/**
 * The renderer switch (design spec §8.3), with the three.js scene replaced by a recording fake.
 * jsdom has no WebGL, so these tests stand in a WebGL2-capable browser: the global exists and
 * `canvas.getContext("webgl2")` hands back a context object. The real scene is checked in Chrome
 * (tests/test_e2e_home_shell_147.py); the geometry it draws is geometry.test.ts's.
 */
type FakeScene = { [K in keyof EventSceneHandle]: ReturnType<typeof vi.fn> } & {
  options: EventSceneOptions;
};

const sceneModule = vi.hoisted(() => {
  const scenes: FakeScene[] = [];
  return {
    scenes,
    createEventScene: vi.fn((options: EventSceneOptions) => {
      const scene = {
        options,
        setModel: vi.fn(),
        setPalette: vi.fn(),
        setSize: vi.fn(),
        setVisible: vi.fn(),
        setPointer: vi.fn(),
        setDrag: vi.fn(),
        setMarkOpacity: vi.fn(),
        setMarkDraw: vi.fn(),
        setSectorOpacity: vi.fn(),
        dispose: vi.fn(),
      } as FakeScene;
      scenes.push(scene);
      return scene;
    }),
  };
});

vi.mock("./eventScene", () => ({ createEventScene: sceneModule.createEventScene }));

let loseContext: ReturnType<typeof vi.fn>;
let contextAvailable: boolean;
let reducedMotion: boolean;
let motionListeners: Set<unknown>;

/** The restore delay and the 30 s loss window; frames stay real so the mount still runs. */
const fakeClock = () => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });

const nextFrame = () => new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));

/** The mount waits for the first paint (two frames); then the mocked import resolves. */
async function sceneLoaded(): Promise<void> {
  await act(async () => {
    await nextFrame();
    await nextFrame();
    await vi.dynamicImportSettled();
  });
}

const box = () => document.querySelector<HTMLElement>(".pf-det-box")!;
const canvases = () => box().querySelectorAll("canvas");

/** The scene's first frame: the renderer switches over only once WebGL has really painted. */
function firstFrame(scene: FakeScene): void {
  act(() => scene.options.onFirstFrame?.());
}

function loseTheContext(): void {
  act(() => {
    canvases()[0].dispatchEvent(new Event("webglcontextlost"));
  });
}

describe("EventDisplay renderer switch", () => {
  beforeEach(() => {
    sceneModule.scenes.length = 0;
    sceneModule.createEventScene.mockClear();
    loseContext = vi.fn();
    contextAvailable = true;
    reducedMotion = false;
    motionListeners = new Set();

    vi.stubGlobal("WebGL2RenderingContext", class {});
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query.includes("reduced-motion") ? reducedMotion : false,
      addEventListener: (_: string, listener: unknown) => motionListeners.add(listener),
      removeEventListener: (_: string, listener: unknown) => motionListeners.delete(listener),
    }));
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(() => 820);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(() => 820);
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation((() =>
      contextAvailable
        ? { getExtension: () => ({ loseContext }) }
        : null) as unknown as HTMLCanvasElement["getContext"]);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    delete document.documentElement.dataset.theme;
  });

  it("paints the SVG first, then hands its own WebGL2 context to the lazy scene and switches after its first frame", async () => {
    const { rerender } = render(<EventDisplay model={ILLUSTRATIVE_EVENT} className="custom" />);
    // The SVG is the picture until the scene has painted
    expect(box().dataset.renderer).toBe("svg");
    await sceneLoaded();

    expect(sceneModule.createEventScene).toHaveBeenCalledTimes(1);
    const [scene] = sceneModule.scenes;
    expect(canvases()).toHaveLength(1);
    expect(scene.options.canvas).toBe(canvases()[0]);
    expect(scene.options.context).toBeTruthy();
    expect(scene.options.model).toBe(ILLUSTRATIVE_EVENT);
    expect(scene.options.size).toEqual([820, 820]);
    expect(box().dataset.renderer).toBe("svg");

    firstFrame(scene);
    expect(box().dataset.renderer).toBe("webgl");
    expect(box().classList.contains("custom")).toBe(true);
    // The same accessible picture as the SVG renderer: one named image, the canvas hidden
    const img = screen.getByRole("img");
    expect(img.tagName.toLowerCase()).toBe("svg");
    expect(img.getAttribute("aria-label")).toBe(describeEvent(ILLUSTRATIVE_EVENT));
    expect(canvases()[0].getAttribute("aria-hidden")).toBe("true");

    // A new model goes to the live scene, not to a rebuilt one
    rerender(<EventDisplay model={EMPTY_EVENT} className="custom" />);
    expect(scene.setModel).toHaveBeenLastCalledWith(EMPTY_EVENT);
    expect(sceneModule.scenes).toHaveLength(1);
  });

  it("stays on the SVG and never loads the scene when a WebGL2 context cannot be created", async () => {
    contextAvailable = false;
    render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    await sceneLoaded();

    expect(sceneModule.createEventScene).not.toHaveBeenCalled();
    expect(canvases()).toHaveLength(0);
    expect(box().dataset.renderer).toBe("svg");
  });

  it("keeps the SVG renderer only under prefers-reduced-motion (§9), also when it turns on live", async () => {
    reducedMotion = true;
    const first = render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    await sceneLoaded();
    expect(sceneModule.createEventScene).not.toHaveBeenCalled();
    expect(canvases()).toHaveLength(0);
    expect(box().dataset.renderer).toBe("svg");
    first.unmount();

    reducedMotion = false;
    render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    firstFrame(scene);
    reducedMotion = true;
    act(() => motionListeners.forEach((listener) => (listener as () => void)()));
    expect(scene.dispose).toHaveBeenCalledTimes(1);
    expect(canvases()).toHaveLength(0);
    expect(box().dataset.renderer).toBe("svg");
  });

  it("drops to the SVG at once when the context is lost, then rebuilds on a fresh canvas after 1.5 s", async () => {
    render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    await sceneLoaded();
    const [first] = sceneModule.scenes;
    firstFrame(first);
    const lostCanvas = canvases()[0];

    fakeClock();
    loseTheContext();
    expect(first.dispose).toHaveBeenCalledTimes(1);
    expect(box().dataset.renderer).toBe("svg");
    expect(canvases()).toHaveLength(0);

    act(() => {
      vi.advanceTimersByTime(1499);
    });
    await sceneLoaded();
    expect(sceneModule.scenes).toHaveLength(1);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    await sceneLoaded();
    vi.useRealTimers();
    expect(sceneModule.scenes).toHaveLength(2);
    expect(canvases()).toHaveLength(1);
    expect(canvases()[0]).not.toBe(lostCanvas);
  });

  it("stays on the SVG after more than two context losses inside 30 s", async () => {
    render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    await sceneLoaded();

    // Two losses in quick succession are each rebuilt; the third within the window is not
    for (const expectedScenes of [2, 3, 3]) {
      fakeClock();
      loseTheContext();
      act(() => {
        vi.advanceTimersByTime(1500);
      });
      vi.useRealTimers();
      await sceneLoaded();
      expect(sceneModule.scenes).toHaveLength(expectedScenes);
    }
    expect(canvases()).toHaveLength(0);
    expect(box().dataset.renderer).toBe("svg");
  });

  it("never starts WebGL before the first paint, and disposes the scene and its canvas on unmount", async () => {
    const getContext = vi.mocked(HTMLCanvasElement.prototype.getContext);
    const early = render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    expect(getContext).not.toHaveBeenCalled();
    early.unmount();
    await sceneLoaded();
    expect(getContext).not.toHaveBeenCalled();
    expect(sceneModule.createEventScene).not.toHaveBeenCalled();

    const { unmount } = render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    const canvas = canvases()[0];
    unmount();
    expect(scene.dispose).toHaveBeenCalledTimes(1);
    expect(canvas.isConnected).toBe(false);
  });

  it("re-reads its colours from the --pf-* tokens when the theme changes", async () => {
    // The mechanism home.css uses: the dark rule re-declares the token. jsdom does not inherit
    // custom properties, so the box itself carries the rule's class here.
    const sheet = document.createElement("style");
    sheet.textContent =
      ".pf-t { --pf-claude: #111111; } :root[data-theme='dark'] .pf-t { --pf-claude: #00A972; }";
    document.head.appendChild(sheet);
    render(<EventDisplay model={ILLUSTRATIVE_EVENT} className="pf-t" />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    expect(scene.options.palette.claude).toBe("#111111");

    await act(async () => {
      document.documentElement.dataset.theme = "dark";
      await Promise.resolve();
    });
    sheet.remove();
    expect(scene.setPalette).toHaveBeenCalledTimes(1);
    expect(scene.setPalette.mock.lastCall![0].claude).toBe("#00A972");
  });

  it("mirrors each mark's line and block opacity into the scene, so hover isolation still shows", async () => {
    render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    firstFrame(scene);

    // Home's isolation (data-dim) fades a group's children and may keep the result block lit
    const other = box().querySelector<SVGGElement>('[data-mark="run-2"]')!;
    await act(async () => {
      other.querySelector<SVGPathElement>(".pf-det-run")!.style.opacity = "0.25";
      await Promise.resolve();
      await nextFrame();
    });
    const opacity = scene.setMarkOpacity.mock.lastCall![0];
    expect(opacity["run-2"]).toEqual({ line: 0.25, block: 1 });
    expect(opacity["run-1"]).toEqual({ line: 1, block: 1 });
  });

  it("mirrors a stopped run's halt block and a judge flag's branch and outlines too (#169)", async () => {
    const model = {
      ...EMPTY_EVENT,
      runs: [{ id: "r", agent: "codex" as const, heading: -40, rho: 900, state: "stopped" as const }],
      flags: [{ id: "f", agent: "claude" as const, heading: -60, rho: 900, key: "A" }],
    };
    render(<EventDisplay model={model} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    await act(async () => {
      box().querySelector<SVGElement>(".pf-det-halt")!.style.opacity = "0.5";
      box().querySelector<SVGElement>(".pf-det-flag-run")!.style.opacity = "0.25";
      await Promise.resolve();
      await nextFrame();
    });
    const opacity = scene.setMarkOpacity.mock.lastCall![0];
    expect(opacity.r).toEqual({ line: 1, block: 0.5 });
    expect(opacity.f).toEqual({ line: 0.25, block: 1 });
  });

  it("mirrors the collision's draw-on into the scene, from its first frame until the marks settle", async () => {
    render(<EventDisplay model={ILLUSTRATIVE_EVENT} />);
    const run1 = box().querySelector<SVGGElement>('[data-mark="run-1"]')!;
    // Home's collision (home/motion.ts) is under way when the scene arrives
    run1.dataset.draw = "0.4";
    run1.dataset.land = "0";
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    expect(scene.setMarkDraw.mock.lastCall![0]).toEqual({ "run-1": { line: 0.4, block: 0 } });

    await act(async () => {
      run1.dataset.draw = "1";
      run1.dataset.land = "0.5";
      await Promise.resolve();
      await nextFrame();
    });
    expect(scene.setMarkDraw.mock.lastCall![0]).toEqual({ "run-1": { line: 1, block: 0.5 } });

    await act(async () => {
      delete run1.dataset.draw;
      delete run1.dataset.land;
      await Promise.resolve();
      await nextFrame();
    });
    expect(scene.setMarkDraw.mock.lastCall![0]).toEqual({});
  });

  it("mirrors each quadrant's highlight opacity into the scene, so a chip's cross-fade shows", async () => {
    render(<EventDisplay model={{ ...EMPTY_EVENT, track: "mcpm" }} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    const quad = (track: string) =>
      box().querySelector<SVGPathElement>(`.pf-det-quad[data-track="${track}"]`)!;

    // Mid cross-fade (home.css transitions each quadrant's opacity over 200 ms)
    await act(async () => {
      quad("mcpm").style.opacity = "0.03";
      quad("built_on").style.opacity = "0.06";
      await Promise.resolve();
      await nextFrame();
    });
    const opacity = scene.setSectorOpacity.mock.lastCall![0];
    expect(opacity.mcpm).toBeCloseTo(0.03);
    expect(opacity.built_on).toBeCloseTo(0.06);
    expect(Object.keys(opacity).sort()).toEqual(["built_on", "connected_isv", "delta_sharing", "mcpm"]);
  });
});
