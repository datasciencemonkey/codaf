import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FactoryCanvas3D } from "./FactoryCanvas3D";
import type { FabricSceneHandle, FabricSceneOptions } from "./factoryScene";
import type { PlacedTopology } from "./factoryTopology";

/**
 * WebGL lifecycle of the topology strip, with the Three.js scene replaced by a recording fake.
 * jsdom has no WebGL, so these tests stand in a WebGL2-capable browser: the global exists and
 * `canvas.getContext("webgl2")` hands back a context object.
 */
type FakeScene = { [K in keyof FabricSceneHandle]: ReturnType<typeof vi.fn> } & {
  options: FabricSceneOptions;
};

const sceneModule = vi.hoisted(() => {
  const scenes: FakeScene[] = [];
  return {
    scenes,
    createFabricScene: vi.fn((options: FabricSceneOptions) => {
      const scene = {
        options,
        setModel: vi.fn(),
        setPalette: vi.fn(),
        setReducedMotion: vi.fn(),
        setVisible: vi.fn(),
        setPointer: vi.fn(),
        dispose: vi.fn(),
      } as FakeScene;
      scenes.push(scene);
      return scene;
    }),
  };
});

vi.mock("./factoryScene", () => ({ createFabricScene: sceneModule.createFabricScene }));

const healthy = {
  workerPaused: false,
  authState: "RUNNING",
  githubLogin: "datasciencemonkey",
  runs: [{ run_id: "run-1", target: "sandbox", state: "running" }],
};

let loseContext: ReturnType<typeof vi.fn>;
let contextAvailable: boolean;
let stripWidth: number;
let resizeCallbacks: (() => void)[];
let motionListeners: Set<unknown>;

/** Lets the mocked `import("./factoryScene")` resolve and React apply what follows. */
async function sceneLoaded(): Promise<void> {
  await act(async () => {
    await vi.dynamicImportSettled();
  });
}

function resizeTo(width: number): void {
  stripWidth = width;
  act(() => resizeCallbacks.forEach((callback) => callback()));
}

const strip = () => screen.getByTestId("factory-topology");
const canvases = () => strip().querySelectorAll("canvas");
const lastModel = (scene: FakeScene) => scene.setModel.mock.lastCall![0] as PlacedTopology;

describe("FactoryCanvas3D WebGL lifecycle", () => {
  beforeEach(() => {
    sceneModule.scenes.length = 0;
    sceneModule.createFabricScene.mockClear();
    loseContext = vi.fn();
    contextAvailable = true;
    stripWidth = 960;
    resizeCallbacks = [];
    motionListeners = new Set();

    vi.stubGlobal("WebGL2RenderingContext", class {});
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener: (_: string, listener: unknown) => motionListeners.add(listener),
      removeEventListener: (_: string, listener: unknown) => motionListeners.delete(listener),
    }));
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(callback: () => void) {
          resizeCallbacks.push(callback);
        }
        observe() {}
        disconnect() {}
      }
    );
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(() => stripWidth);
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation((() =>
      contextAvailable
        ? { getExtension: () => ({ loseContext }) }
        : null) as unknown as HTMLCanvasElement["getContext"]);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("hands its own WebGL2 context to the lazy scene and switches over after the first frame", async () => {
    render(<FactoryCanvas3D {...healthy} />);
    await sceneLoaded();

    expect(sceneModule.createFabricScene).toHaveBeenCalledTimes(1);
    const [scene] = sceneModule.scenes;
    expect(canvases()).toHaveLength(1);
    expect(scene.options.canvas).toBe(canvases()[0]);
    expect(scene.options.context).toBeTruthy();
    expect(scene.options.reducedMotion).toBe(false);
    expect(lastModel(scene)).toMatchObject({ width: 960, paused: false });
    expect(motionListeners.size).toBe(1);

    // The SVG stays the visible layer until the scene has actually painted
    expect(strip().dataset.renderer).toBe("svg");
    act(() => scene.options.onFirstFrame?.());
    expect(strip().dataset.renderer).toBe("webgl");
  });

  it("keeps the SVG and never loads the scene when a WebGL2 context cannot be created", async () => {
    contextAvailable = false;
    render(<FactoryCanvas3D {...healthy} />);
    await sceneLoaded();

    expect(sceneModule.createFabricScene).not.toHaveBeenCalled();
    expect(canvases()).toHaveLength(0);
    expect(strip().dataset.renderer).toBe("svg");
  });

  it("builds no scene if it unmounts before the chunk arrives, and releases the context", async () => {
    const { unmount } = render(<FactoryCanvas3D {...healthy} />);
    unmount();
    await sceneLoaded();

    expect(sceneModule.createFabricScene).not.toHaveBeenCalled();
    expect(loseContext).toHaveBeenCalledTimes(1);
    expect(motionListeners.size).toBe(0);
  });

  it("disposes the scene and removes its canvas and listeners on collapse and on unmount", async () => {
    const { rerender, unmount } = render(<FactoryCanvas3D {...healthy} />);
    await sceneLoaded();
    const [first] = sceneModule.scenes;
    act(() => first.options.onFirstFrame?.());

    rerender(<FactoryCanvas3D {...healthy} collapsed />);
    expect(first.dispose).toHaveBeenCalledTimes(1);
    expect(canvases()).toHaveLength(0);
    expect(motionListeners.size).toBe(0);
    expect(strip().dataset.renderer).toBe("none");

    rerender(<FactoryCanvas3D {...healthy} />);
    await sceneLoaded();
    expect(sceneModule.scenes).toHaveLength(2);
    expect(canvases()).toHaveLength(1);

    unmount();
    expect(sceneModule.scenes[1].dispose).toHaveBeenCalledTimes(1);
    expect(first.dispose).toHaveBeenCalledTimes(1);
  });

  it("forwards pause, suspension and pointer leave to the live scene", async () => {
    const { rerender } = render(<FactoryCanvas3D {...healthy} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    expect(scene.setVisible).toHaveBeenLastCalledWith(true);

    rerender(<FactoryCanvas3D {...healthy} workerPaused />);
    expect(lastModel(scene).paused).toBe(true);
    // The run keeps `active` so the scene can ease its packets to rest instead of dropping them
    expect(lastModel(scene).runs[0]).toMatchObject({ active: true, flowing: false });

    rerender(<FactoryCanvas3D {...healthy} workerPaused suspended />);
    expect(scene.setVisible).toHaveBeenLastCalledWith(false);
    rerender(<FactoryCanvas3D {...healthy} workerPaused />);
    expect(scene.setVisible).toHaveBeenLastCalledWith(true);

    fireEvent.pointerLeave(strip().querySelector(".codaf-fabric-stage")!);
    expect(scene.setPointer).toHaveBeenLastCalledWith(0, 0);
    expect(scene.dispose).not.toHaveBeenCalled();
  });

  it("hands an offline worker to the live scene so it eases the flow to rest (#107)", async () => {
    const { rerender } = render(<FactoryCanvas3D {...healthy} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;
    expect(lastModel(scene)).toMatchObject({ paused: false, offline: false });

    rerender(<FactoryCanvas3D {...healthy} workerOnline={false} />);
    expect(lastModel(scene)).toMatchObject({ paused: false, offline: true });
    expect(lastModel(scene).hub.detail).toBe("Worker offline");
    expect(lastModel(scene).runs[0]).toMatchObject({ active: true, flowing: false });

    rerender(<FactoryCanvas3D {...healthy} workerOnline />);
    expect(lastModel(scene)).toMatchObject({ offline: false });
    expect(lastModel(scene).runs[0]).toMatchObject({ active: true, flowing: true });
  });

  it("drops to the SVG when the context is lost, then rebuilds on a fresh canvas", async () => {
    render(<FactoryCanvas3D {...healthy} />);
    await sceneLoaded();
    const [first] = sceneModule.scenes;
    act(() => first.options.onFirstFrame?.());
    const lostCanvas = canvases()[0];

    vi.useFakeTimers();
    act(() => {
      lostCanvas.dispatchEvent(new Event("webglcontextlost"));
    });
    expect(first.dispose).toHaveBeenCalledTimes(1);
    expect(strip().dataset.renderer).toBe("svg");
    expect(canvases()).toHaveLength(0);

    act(() => {
      vi.advanceTimersByTime(1500);
    });
    vi.useRealTimers();
    await sceneLoaded();
    expect(sceneModule.scenes).toHaveLength(2);
    expect(canvases()).toHaveLength(1);
    expect(canvases()[0]).not.toBe(lostCanvas);
  });

  it("stops rebuilding a context that keeps dying", async () => {
    render(<FactoryCanvas3D {...healthy} />);
    await sceneLoaded();

    // Two losses in quick succession are each rebuilt; the third within the window is not
    for (const expectedScenes of [2, 3, 3]) {
      vi.useFakeTimers();
      act(() => {
        canvases()[0].dispatchEvent(new Event("webglcontextlost"));
      });
      act(() => {
        vi.advanceTimersByTime(1500);
      });
      vi.useRealTimers();
      await sceneLoaded();
      expect(sceneModule.scenes).toHaveLength(expectedScenes);
    }
    expect(canvases()).toHaveLength(0);
    expect(strip().dataset.renderer).toBe("svg");
  });

  it("folds below 560px and only unfolds once clearly wider, so a scrollbar cannot make it flap", async () => {
    render(<FactoryCanvas3D {...healthy} onToggleCollapsed={() => undefined} />);
    await sceneLoaded();
    const [scene] = sceneModule.scenes;

    resizeTo(700);
    expect(lastModel(scene).width).toBe(700);
    expect(screen.queryByTestId("factory-topology-summary")).toBeNull();

    resizeTo(550);
    expect(screen.getByTestId("factory-topology-summary")).toBeTruthy();
    expect(scene.dispose).toHaveBeenCalledTimes(1);
    expect(canvases()).toHaveLength(0);
    // Folded strips have no collapse control: there is nothing to hide
    expect(screen.queryByTestId("factory-topology-toggle")).toBeNull();

    // Back above the fold point but inside the margin (e.g. the scrollbar went away): stay folded
    resizeTo(575);
    expect(screen.getByTestId("factory-topology-summary")).toBeTruthy();
    expect(sceneModule.scenes).toHaveLength(1);

    resizeTo(590);
    await sceneLoaded();
    expect(screen.queryByTestId("factory-topology-summary")).toBeNull();
    expect(sceneModule.scenes).toHaveLength(2);
  });
});
