import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeRunView } from "../api/fake/runView.fake";
import type { RunView } from "../api/types";
import type { CellSceneHandle, CellSceneOptions } from "./cellScene";
import { LiveCell } from "./LiveCell";
import { runToCellModel } from "./runToCellModel";

/**
 * The live Cell's renderer switch (Floorplan spec §4.3, #227), with the three.js scene replaced
 * by a recording fake. jsdom has no WebGL, so these tests stand in a WebGL2-capable browser. The
 * real scene is checked in Chrome (tests/test_e2e_floor_cuj.py: zero draws at rest, the context
 * lost on unfocus); the picture it draws is cellGeometry.test.ts's.
 */
type FakeScene = { [K in keyof CellSceneHandle]: ReturnType<typeof vi.fn> } & { options: CellSceneOptions };

const sceneModule = vi.hoisted(() => {
  const scenes: FakeScene[] = [];
  return {
    scenes,
    createCellScene: vi.fn((options: CellSceneOptions) => {
      const scene = {
        options,
        setModel: vi.fn(),
        setPalette: vi.fn(),
        setSize: vi.fn(),
        setVisible: vi.fn(),
        setPointer: vi.fn(),
        pulse: vi.fn(),
        dispose: vi.fn(),
      } as FakeScene;
      scenes.push(scene);
      return scene;
    }),
  };
});

vi.mock("./cellScene", () => ({ createCellScene: sceneModule.createCellScene }));

let loseContext: ReturnType<typeof vi.fn>;
let contextAvailable: boolean;
let media: { reducedMotion: boolean; phone: boolean; forcedColors: boolean };
let intersect: ((entries: { isIntersecting: boolean }[]) => void) | null;

const nextFrame = () => new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));

/** The mount waits for the first paint (two frames); then the mocked import resolves. */
async function sceneLoaded(): Promise<void> {
  await act(async () => {
    await nextFrame();
    await nextFrame();
    await vi.dynamicImportSettled();
  });
}

const boxes = () => [...document.querySelectorAll<HTMLElement>(".fp-cell-live")];
const box = () => boxes()[0];
const firstFrame = (scene: FakeScene) => act(() => scene.options.onFirstFrame?.());
const run = (over: Partial<RunView> = {}) => fakeRunView({ event_count: 3, ...over });

describe("LiveCell", () => {
  beforeEach(() => {
    sceneModule.scenes.length = 0;
    sceneModule.createCellScene.mockClear();
    loseContext = vi.fn();
    contextAvailable = true;
    media = { reducedMotion: false, phone: false, forcedColors: false };
    intersect = null;
    vi.stubGlobal("WebGL2RenderingContext", class {});
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query.includes("reduced-motion")
        ? media.reducedMotion
        : query.includes("max-width")
          ? media.phone
          : query.includes("forced-colors")
            ? media.forcedColors
            : false,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
          intersect = callback;
        }
        observe() {}
        disconnect() {}
      },
    );
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(() => 200);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(() => 200);
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation((() =>
      contextAvailable ? { getExtension: () => ({ loseContext }) } : null) as unknown as HTMLCanvasElement["getContext"]);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    delete document.documentElement.dataset.theme;
  });

  it("paints the S1 SVG Cell first, hands its own WebGL2 context to the lazy scene, and switches after the scene's first frame", async () => {
    const view = run();
    const { rerender, unmount } = render(<LiveCell run={view} eventCount={3} />);
    expect(box().dataset.renderer).toBe("svg");
    await sceneLoaded();

    const [scene] = sceneModule.scenes;
    const canvas = box().querySelector("canvas")!;
    expect(scene.options.canvas).toBe(canvas);
    expect(scene.options.model).toEqual(runToCellModel(view));
    // A live run: the camera dollies in once, from the plan view the SVG shows
    expect([scene.options.dolly, scene.options.size]).toEqual([true, [200, 200]]);
    expect(box().dataset.renderer).toBe("svg");
    firstFrame(scene);
    expect(box().dataset.renderer).toBe("webgl");
    // Still one named picture: the SVG, with the canvas hidden from assistive tech
    expect(screen.getByRole("img").tagName.toLowerCase()).toBe("svg");
    expect(screen.getByRole("img").getAttribute("aria-label")).toBe(runToCellModel(view).description);
    expect(canvas.getAttribute("aria-hidden")).toBe("true");

    // A newer view goes to the live scene, which is never rebuilt for it; a theme flip recolours it
    const shipped = run({ state: "in_review", stage: "shipped", pr: { url: "https://github.com/a/b/pull/1", number: 1, state: null } });
    rerender(<LiveCell run={shipped} eventCount={3} />);
    expect(scene.setModel).toHaveBeenLastCalledWith(runToCellModel(shipped));
    act(() => {
      document.documentElement.dataset.theme = "dark";
    });
    await act(async () => {});
    expect(scene.setPalette).toHaveBeenCalled();
    expect(sceneModule.scenes).toHaveLength(1);

    unmount();
    expect(scene.dispose).toHaveBeenCalledTimes(1);
  });

  it("pulses the scene once per event it saw arrive, coalesced to one per 500 ms, and never for the count it opened with", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    const view = run();
    const { rerender } = render(<LiveCell run={view} eventCount={3} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    expect(scene.pulse).not.toHaveBeenCalled();

    rerender(<LiveCell run={view} eventCount={4} />);
    expect(scene.pulse).toHaveBeenCalledTimes(1);
    // A burst inside the window: one more pulse, at its end
    rerender(<LiveCell run={view} eventCount={5} />);
    rerender(<LiveCell run={view} eventCount={7} />);
    expect(scene.pulse).toHaveBeenCalledTimes(1);
    act(() => vi.advanceTimersByTime(500));
    expect(scene.pulse).toHaveBeenCalledTimes(2);
    act(() => vi.advanceTimersByTime(2000));
    expect(scene.pulse).toHaveBeenCalledTimes(2);
    // The live count can fall (a poll overtakes streamed lines it does not count): the next
    // real event still pulses
    rerender(<LiveCell run={view} eventCount={6} />);
    rerender(<LiveCell run={view} eventCount={7} />);
    expect(scene.pulse).toHaveBeenCalledTimes(3);
  });

  it("stays the SVG Cell under reduced motion, on a phone, in forced colors and without WebGL2; there a fresh event still pulses the SVG, unless motion is reduced", async () => {
    for (const setup of [
      () => (media.reducedMotion = true),
      () => (media.phone = true),
      () => (media.forcedColors = true),
      () => (contextAvailable = false),
    ]) {
      setup();
      const { rerender, unmount } = render(<LiveCell run={run()} eventCount={3} />);
      await sceneLoaded();
      expect(box().dataset.renderer).toBe("svg");
      expect(box().querySelector("canvas")).toBeNull();
      rerender(<LiveCell run={run()} eventCount={4} />);
      expect(box().querySelectorAll(".fp-cell-pulse")).toHaveLength(media.reducedMotion ? 0 : 1);
      unmount();
      media = { reducedMotion: false, phone: false, forcedColors: false };
      contextAvailable = true;
    }
    expect(sceneModule.createCellScene).not.toHaveBeenCalled();
  });

  it("drops to the SVG at once when the context is lost, without replaying the scene's pulse, then rebuilds on a fresh canvas", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    const { rerender } = render(<LiveCell run={run()} eventCount={3} />);
    await sceneLoaded();
    const [first] = sceneModule.scenes;
    firstFrame(first);
    rerender(<LiveCell run={run()} eventCount={4} />);
    expect(first.pulse).toHaveBeenCalledTimes(1);
    act(() => {
      box().querySelector("canvas")!.dispatchEvent(new Event("webglcontextlost"));
    });
    expect(box().dataset.renderer).toBe("svg");
    expect(first.dispose).toHaveBeenCalledTimes(1);
    expect(box().querySelector("canvas")).toBeNull();
    // The event was already shown by the scene: the SVG does not play it again
    expect(box().querySelector(".fp-cell-pulse")).toBeNull();

    act(() => vi.advanceTimersByTime(1500));
    await sceneLoaded();
    expect(sceneModule.scenes).toHaveLength(2);
    expect(sceneModule.scenes[1].options.canvas).not.toBe(first.options.canvas);
  });

  it("holds one WebGL context for the whole app: a second live Cell takes it from the first", async () => {
    const a = run({ run_id: "run_a" });
    const { rerender } = render(<LiveCell key="a" run={a} eventCount={3} />);
    await sceneLoaded();
    firstFrame(sceneModule.scenes[0]);
    rerender(
      <>
        <LiveCell key="a" run={a} eventCount={3} />
        <LiveCell key="b" run={run({ run_id: "run_b", seq: 9 })} eventCount={3} />
      </>,
    );
    await sceneLoaded();
    const [first, second] = sceneModule.scenes;
    expect(first.dispose).toHaveBeenCalledTimes(1);
    expect(second.dispose).not.toHaveBeenCalled();
    expect(boxes().map((el) => [el.dataset.renderer, el.querySelectorAll("canvas").length])).toEqual([
      ["svg", 0],
      ["svg", 1],
    ]);
  });

  it("pauses off-screen and in a hidden tab", async () => {
    render(<LiveCell run={run()} eventCount={3} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    act(() => intersect!([{ isIntersecting: false }]));
    expect(scene.setVisible).toHaveBeenLastCalledWith(false);
    act(() => intersect!([{ isIntersecting: true }]));
    expect(scene.setVisible).toHaveBeenLastCalledWith(true);
    vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(scene.setVisible).toHaveBeenLastCalledWith(false);
  });

  it("tilts with a mouse on a live run; a finished run is one still frame: no dolly, no tilt", async () => {
    const { unmount } = render(<LiveCell run={run()} eventCount={3} />);
    await sceneLoaded();
    const tilt = (pointerType: string) =>
      act(() => {
        // jsdom has no PointerEvent: a MouseEvent named pointermove, with the pointer's type
        const event = new MouseEvent("pointermove", { bubbles: true, clientX: 150, clientY: 50 });
        Object.defineProperty(event, "pointerType", { value: pointerType });
        box().dispatchEvent(event);
      });
    tilt("touch");
    expect(sceneModule.scenes[0].setPointer).not.toHaveBeenCalled();
    tilt("mouse");
    expect(sceneModule.scenes[0].setPointer).toHaveBeenCalledTimes(1);
    unmount();

    render(<LiveCell run={run({ state: "done", stage: "shipped", pr: { url: "https://github.com/a/b/pull/1", number: 1, state: null } })} eventCount={3} />);
    await sceneLoaded();
    const finished = sceneModule.scenes[1];
    expect(finished.options.dolly).toBe(false);
    tilt("mouse");
    expect(finished.setPointer).not.toHaveBeenCalled();
  });
});
