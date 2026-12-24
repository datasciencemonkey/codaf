import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import type { TerminalScreen } from "../floor/terminalScreen";
import { useRunTerminal } from "./useRunTerminal";

// Open terminal's socket (design 2026-12-23 "Edge cases", must-have 9; #348's relay), through
// the real client on the fake relay: attach at the pane's size and send nothing, expiry
// reconnects silently, a starting worker is tried until it is up, a restart, a drop or a silent
// socket reconnects with backoff and then says so, and a hidden tab stops after 15 minutes.

const RUN = "run_50conn";
const STARTING = "run_53shar";
const flush = () => act(async () => {});
const tick = (ms: number) => act(async () => void vi.advanceTimersByTime(ms));

function recordingScreen() {
  const calls: string[] = [];
  const screen: TerminalScreen = {
    write: (b) => calls.push(`write ${new TextDecoder().decode(b).length > 0}`),
    reset: () => calls.push("reset"),
    resize: (c, r) => calls.push(`resize ${c}x${r}`),
    fit: () => {},
    input: () => {},
    focus: () => {},
    dispose: () => {},
  };
  return { screen, calls };
}

function mount(runId = RUN) {
  const api = createFakeApi("openTerminal");
  const wrapper = ({ children }: { children: ReactNode }) => <ApiProvider api={api}>{children}</ApiProvider>;
  return { api, hook: renderHook(() => useRunTerminal(runId), { wrapper }) };
}

const sockets = (api: FakeApi) => api.fake.terminals;
const run = (api: FakeApi, id = RUN) => api.fake.world.runs.find((r) => r.run_id === id)!;
const ping = { event: "terminal_ping", data: { at: "2026-12-24T00:00:25Z" } };

function setVisibility(state: "hidden" | "visible") {
  Object.defineProperty(document, "visibilityState", { value: state, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("useRunTerminal", () => {
  beforeEach(() => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }));
  afterEach(() => {
    vi.useRealTimers();
    setVisibility("visible");
  });

  it("attaches, draws the seed at the pane's size, and sends the relay nothing", async () => {
    const { api, hook } = mount();
    expect(hook.result.current.phase).toBe("connecting");
    await flush();
    expect(hook.result.current.phase).toBe("watching");
    expect(hook.result.current.opened).toMatchObject({ sharedSandbox: false });
    // A screen that loads after the seed still gets it, at the pane's 80x24
    const { screen, calls } = recordingScreen();
    act(() => void hook.result.current.attach(screen));
    expect(calls).toEqual(["reset", "resize 80x24", "write true"]);
    act(() => sockets(api)[0].emit(ping));
    expect(sockets(api)[0].sent).toEqual([]);
  });

  it("reconnects at once and silently when the browser token expires, never loops, and says to reload when it can't", async () => {
    const { api, hook } = mount();
    await flush();
    act(() => sockets(api)[0].emit(ping)); // a socket that has proven itself
    act(() => sockets(api)[0].end(4401));
    expect(hook.result.current.phase).toBe("watching");
    await flush();
    expect(sockets(api)).toHaveLength(2);
    expect(hook.result.current.phase).toBe("watching");
    // Opened, then expired at once (a token inside the clock skew): no second silent try
    act(() => sockets(api)[1].end(4401));
    await flush();
    expect(sockets(api)).toHaveLength(2);
    expect(hook.result.current.phase).toBe("expired");
  });

  it("reconnects an Omni socket once when it loses the sign-in, so the relay can take the direct path", async () => {
    const { api, hook } = mount();
    await flush();
    run(api).terminal = { direct: true };
    act(() => sockets(api)[0].end(4403));
    await flush();
    expect(sockets(api)).toHaveLength(2);
    expect(hook.result.current.opened?.source).toBe("sandbox_bridge");
    expect(hook.result.current.phase).toBe("watching");
    // The direct path refused too: said, not tried again
    act(() => sockets(api)[1].end(4403));
    await flush();
    expect(sockets(api)).toHaveLength(2);
    expect(hook.result.current.phase).toBe("signedOut");
  });

  it("reconnects view-only with backoff after a restart, a drop or a silent minute, then offers Try again", async () => {
    const { api, hook } = mount();
    await flush();
    act(() => sockets(api)[0].end(1012));
    expect(hook.result.current.phase).toBe("restarting");
    await tick(999);
    expect(sockets(api)).toHaveLength(1);
    await tick(1);
    await flush();
    expect(hook.result.current.phase).toBe("watching");

    // No frame for a minute (the relay pings every 25 s): the socket is dead
    await tick(60_000);
    expect(sockets(api)[1].closedWith).toBe(4000);
    expect(hook.result.current.phase).toBe("reconnecting");

    run(api).terminal = { refuse: 1006 };
    for (let i = 0; i < 8; i += 1) {
      await tick(30_000);
      await flush();
    }
    expect(hook.result.current.phase).toBe("error");
    const tries = sockets(api).length;
    run(api).terminal = undefined;
    act(() => hook.result.current.retry());
    await flush();
    expect(sockets(api)).toHaveLength(tries + 1);
    expect(hook.result.current.phase).toBe("watching");
  });

  it("stops watching after 15 minutes in a hidden tab, and picks up again when the tab is back", async () => {
    const { api, hook } = mount();
    await flush();
    act(() => setVisibility("hidden"));
    for (let i = 0; i < 17; i += 1) {
      act(() => sockets(api)[0].emit(ping));
      await tick(50_000);
    }
    expect(sockets(api)[0].closedWith).toBeNull();
    act(() => sockets(api)[0].emit(ping));
    await tick(50_000);
    expect(sockets(api)[0].closedWith).toBe(1000);
    expect(hook.result.current.phase).toBe("paused");
    act(() => setVisibility("visible"));
    await flush();
    expect(sockets(api)).toHaveLength(2);
    expect(hook.result.current.phase).toBe("watching");
  });

  it("says the worker is starting, and attaches on its own once it is up", async () => {
    const { api, hook } = mount(STARTING);
    await flush();
    expect(hook.result.current.phase).toBe("waiting");
    // The relay refused 4425; the worker comes up, and the next try attaches
    act(() => api.fake.advance(6000));
    await tick(2000);
    await flush();
    expect(sockets(api)).toHaveLength(2);
    expect(hook.result.current.phase).toBe("watching");
    expect(run(api, STARTING).state).toBe("running");
  });

  it("takes control with a ticket sent as the socket's first frame, types as binary, redraws on each mode change, and hands back", async () => {
    const { api, hook } = mount();
    run(api).terminal = undefined; // its worker idle: what is typed goes straight through
    await flush();
    const { screen, calls } = recordingScreen();
    act(() => void hook.result.current.attach(screen));
    expect(hook.result.current.control).toMatchObject({ mode: "view", canTakeControl: true, writer: null });

    await act(() => hook.result.current.takeControl("fake-csrf"));
    const socket = sockets(api)[0];
    // The ticket the POST minted for this socket is the first frame it sent: never in the URL
    expect(api.fake.requests).toContain(`POST /api/runs/${RUN}/terminal/control`);
    expect(socket.path).toBe(`/ws/runs/${RUN}/terminal`);
    expect(JSON.parse(socket.sent[0])).toMatchObject({ type: "take_control", ticket: expect.any(String) });
    expect(hook.result.current.control).toMatchObject({ mode: "control", writer: "this", reason: "granted" });
    // A fresh seed follows the grant, onto a cleared screen
    expect(calls.slice(-2)).toEqual(["reset", "write true"]);

    act(() => hook.result.current.type("ls"));
    expect(socket.input).toEqual(["ls"]);
    expect(socket.sent).toHaveLength(1); // input is never a text frame
    // xterm's own answers aren't typing; a paste past the relay's 64 KiB cap is said, not sent
    act(() => hook.result.current.type("\x1b[?12;40R\x1b[I"));
    act(() => hook.result.current.type("x".repeat(64 * 1024 + 1)));
    expect(socket.input).toEqual(["ls"]);
    expect(hook.result.current.said?.text).toBe("That paste is over 64 KiB, so it wasn't sent. Paste less at a time.");

    act(() => hook.result.current.handBack());
    expect(JSON.parse(socket.sent[1])).toEqual({ type: "hand_back" });
    expect(hook.result.current.control?.mode).toBe("view");
    expect(hook.result.current.said?.text).toBe("You handed back control. Watching, view-only.");
    // Watching again: what is typed goes nowhere
    act(() => hook.result.current.type("x"));
    expect(socket.input).toEqual(["ls"]);
  });

  it("says why it couldn't take control, and that control ended when the socket dropped", async () => {
    const { api, hook } = mount();
    await flush();
    // Another tab of this run holds control: this one says so, until that one closes
    const other = api.runTerminal.open(RUN)!;
    await flush();
    const otherId = api.fake.terminals[1].controlId;
    await act(async () => {
      const reply = await api.runTerminal.takeControl(RUN, otherId, "fake-csrf");
      if (reply.ok && reply.data) other.send(JSON.stringify({ type: "take_control", ticket: reply.data.ticket }));
    });
    expect(hook.result.current.control).toMatchObject({ canTakeControl: false, writer: "other" });
    expect(hook.result.current.control?.blockedReason).toMatch(/^Another tab has control/);
    other.close();
    await flush();
    expect(hook.result.current.control).toMatchObject({ canTakeControl: true, writer: null });

    // The POST refused anyway (a race with another tab): the backend's words, no frame sent
    const post = `POST /api/runs/${RUN}/terminal/control`;
    api.fake.world.failures[post] = { status: 409, body: { detail: "This tab already has control." } };
    await act(() => hook.result.current.takeControl("fake-csrf"));
    expect(hook.result.current.said).toEqual({ tone: "warn", text: "This tab already has control." });
    expect(sockets(api)[0].sent).toEqual([]);
    delete api.fake.world.failures[post];

    await act(() => hook.result.current.takeControl("fake-csrf"));
    expect(hook.result.current.control?.mode).toBe("control");
    act(() => sockets(api)[0].end(1012));
    expect(hook.result.current.control).toBeNull();
    expect(hook.result.current.said).toEqual({ tone: "warn", text: "The connection dropped, so control ended. Take control again once the screen is back." });
  });

  it("sends a ticket only on the socket it was minted for, and never types before the grant", async () => {
    const { api, hook } = mount();
    run(api).terminal = undefined;
    await flush();
    // The relay mints the ticket, but its reply is held while the socket drops and a new one opens
    const transport = api.fake.transport;
    const fetch = transport.fetch.bind(transport);
    let release = () => {};
    const gate = new Promise<void>((done) => (release = done));
    transport.fetch = (input, init) => {
      const reply = fetch(input, init);
      return input.endsWith("/terminal/control") ? gate.then(() => reply) : reply;
    };
    let taking!: Promise<void>;
    act(() => void (taking = hook.result.current.takeControl("fake-csrf")));
    expect(hook.result.current.taking).toBe(true);
    act(() => hook.result.current.type("early"));
    act(() => sockets(api)[0].end(1006));
    await tick(1000);
    await flush();
    expect(sockets(api)).toHaveLength(2);
    release();
    await act(() => taking);
    // Neither socket got it: the old one is gone, and the new one has its own id
    expect(sockets(api).flatMap((sock) => sock.sent)).toEqual([]);
    expect(sockets(api).flatMap((sock) => sock.input)).toEqual([]);
    expect(hook.result.current.taking).toBe(false);
    expect(hook.result.current.said?.text).toBe("The terminal reconnected before control was given. Take control again.");
    expect(hook.result.current.control).toMatchObject({ mode: "view", canTakeControl: true });
  });
});
