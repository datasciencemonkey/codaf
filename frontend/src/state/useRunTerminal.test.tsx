import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { PONG } from "../api/runTerminal";
import type { TerminalSource } from "../floor/terminalModel";
import type { TerminalScreen } from "../floor/terminalScreen";
import { useRunTerminal } from "./useRunTerminal";

// Open terminal's socket (design 2026-12-23 "Edge cases", must-have 9), through the real client
// on the fake relay: attach at the pane's size, expiry reconnects silently, a restart or a drop
// reconnects with backoff and then says so, a hidden tab stops after 15 min, and the run view
// decides when there is a pane at all.

const RUN = "run_50conn";
const STARTING = "run_53shar";
const flush = () => act(async () => {});

function recordingScreen() {
  const calls: string[] = [];
  const screen: TerminalScreen = {
    write: (b) => calls.push(`write ${new TextDecoder().decode(b).length > 0}`),
    reset: () => calls.push("reset"),
    resize: (c, r) => calls.push(`resize ${c}x${r}`),
    fit: () => {},
    dispose: () => {},
  };
  return { screen, calls };
}

function mount(source: TerminalSource = "ready", runId = RUN) {
  const api = createFakeApi("openTerminal");
  const wrapper = ({ children }: { children: ReactNode }) => <ApiProvider api={api}>{children}</ApiProvider>;
  const hook = renderHook(({ s }: { s: TerminalSource }) => useRunTerminal(runId, s), { wrapper, initialProps: { s: source } });
  return { api, hook };
}

const sockets = (api: FakeApi) => api.fake.terminals;
const run = (api: FakeApi) => api.fake.world.runs.find((r) => r.run_id === RUN)!;

function setVisibility(state: "hidden" | "visible") {
  Object.defineProperty(document, "visibilityState", { value: state, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("useRunTerminal", () => {
  afterEach(() => {
    vi.useRealTimers();
    setVisibility("visible");
  });

  it("attaches, draws the seed at the pane's size, and answers a ping with the only frame a viewer sends", async () => {
    const { api, hook } = mount();
    expect(hook.result.current.phase).toBe("connecting");
    await flush();
    expect(hook.result.current.phase).toBe("watching");
    expect(hook.result.current.hello).toMatchObject({ path: "omni_attach", cols: 100, rows: 30, sandboxId: "pf-run-run-50conn-0a1b2c3d4e" });
    // A screen that loads after the seed still gets it, at the pane's size
    const { screen, calls } = recordingScreen();
    act(() => void hook.result.current.attach(screen));
    expect(calls).toEqual(["reset", "resize 100x30", "write true"]);
    act(() => sockets(api)[0].emit({ type: "ping" }));
    expect(sockets(api)[0].sent).toEqual([PONG]);
  });

  it("reconnects at once and silently when the sign-in token expires, and says signed out when it can't", async () => {
    const { api, hook } = mount();
    await flush();
    act(() => sockets(api)[0].end(4401));
    expect(hook.result.current.phase).toBe("watching");
    await flush();
    expect(sockets(api)).toHaveLength(2);
    expect(hook.result.current.phase).toBe("watching");
    // Expired again before the pane came back: the sign-in itself has ended
    run(api).terminal = { refuse: 4401 };
    act(() => sockets(api)[1].end(4401));
    await flush();
    await flush();
    expect(sockets(api)).toHaveLength(3);
    expect(hook.result.current.phase).toBe("signedOut");
  });

  it("reconnects view-only with backoff after a restart or a drop, then offers Try again", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { api, hook } = mount();
    await flush();
    act(() => sockets(api)[0].end(1012));
    expect(hook.result.current.phase).toBe("restarting");
    await act(async () => vi.advanceTimersByTime(999));
    expect(sockets(api)).toHaveLength(1);
    await act(async () => vi.advanceTimersByTime(1));
    await flush();
    expect(hook.result.current.phase).toBe("watching");

    run(api).terminal = { refuse: 1006 };
    act(() => sockets(api)[1].end(1006));
    expect(hook.result.current.phase).toBe("reconnecting");
    for (let i = 0; i < 8; i += 1) {
      await act(async () => vi.advanceTimersByTime(30_000));
      await flush();
    }
    expect(hook.result.current.phase).toBe("lost");
    const tries = sockets(api).length;
    run(api).terminal = undefined;
    act(() => hook.result.current.retry());
    await flush();
    expect(sockets(api)).toHaveLength(tries + 1);
    expect(hook.result.current.phase).toBe("watching");
  });

  it("stops watching after 15 minutes in a hidden tab, and picks up again when the tab is back", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { api, hook } = mount();
    await flush();
    act(() => setVisibility("hidden"));
    await act(async () => vi.advanceTimersByTime(15 * 60_000 - 1));
    expect(sockets(api)[0].closedWith).toBeNull();
    await act(async () => vi.advanceTimersByTime(1));
    expect(sockets(api)[0].closedWith).toBe(1000);
    expect(hook.result.current.phase).toBe("paused");
    act(() => setVisibility("visible"));
    await flush();
    expect(sockets(api)).toHaveLength(2);
    expect(hook.result.current.phase).toBe("watching");
  });

  it("waits while the worker starts, attaches the moment the relay has it, and stops when the Sandbox is gone", async () => {
    const { api, hook } = mount("waiting", STARTING);
    await flush();
    expect(hook.result.current.phase).toBe("waiting");
    // The worker comes up: the relay attaches before the Floor's next read of the run
    act(() => api.fake.advance(6000));
    expect(hook.result.current.phase).toBe("watching");
    hook.rerender({ s: "gone" });
    expect(sockets(api)[0].closedWith).toBe(1000);
    expect(hook.result.current.phase).toBe("gone");
  });
});
