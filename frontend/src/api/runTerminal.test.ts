import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttp } from "./http";
import { createRunTerminalApi, parseFrame } from "./runTerminal";

// Open terminal's wire as the relay speaks it (#348, PR #354; `shared/events.schema.json`
// `terminal_*`): binary frames are the pane's bytes, text frames `{event, data}` JSON. Agent
// output is untrusted, so a frame the panel can't read is dropped, never shown or guessed at.

const json = (v: unknown) => JSON.stringify(v);

describe("the run terminal's frames", () => {
  it("reads the pane's bytes and the relay's four frames, and drops anything else", () => {
    expect(parseFrame(new Uint8Array([104, 105]).buffer)).toEqual({ type: "data", bytes: new Uint8Array([104, 105]) });
    const open = { run_id: "r1", mode: "view", source: "omni_attach", closes_at: "2026-12-24T01:00:00Z", shared_sandbox: true };
    expect(parseFrame(json({ event: "terminal_open", data: open }))).toEqual({
      type: "open",
      source: "omni_attach",
      sharedSandbox: true,
      closesAt: "2026-12-24T01:00:00Z",
    });
    expect(parseFrame(json({ event: "terminal_open", data: { ...open, source: "sandbox_bridge" } }))).toMatchObject({ source: "sandbox_bridge" });
    expect(parseFrame(json({ event: "terminal_state", data: { mode: "view", source: "omni_attach", shared_sandbox: false } }))).toEqual({
      type: "state",
      source: "omni_attach",
      sharedSandbox: false,
    });
    expect(parseFrame(json({ event: "terminal_ping", data: { at: "2026-12-24T00:00:25Z" } }))).toEqual({ type: "ping" });
    expect(parseFrame(json({ event: "terminal_closed", data: { kind: "gone", code: 4410, reason: "The run is closed." } }))).toEqual({
      type: "closed",
      kind: "gone",
      code: 4410,
      reason: "The run is closed.",
    });
    // A kind this build doesn't know keeps its code and words
    expect(parseFrame(json({ event: "terminal_closed", data: { kind: "new_kind", code: 4499, reason: "x" } }))).toMatchObject({ kind: null, code: 4499 });
    // Omnigent's own frames (the relay drops them too), an SSE frame, the old in-band resize, not JSON
    for (const bad of [
      json({ type: "tmux-replies", data: "x" }),
      json({ event: "clipboard-write", data: { text: "pwned" } }),
      json({ event: "run_event", data: { seq: 1 } }),
      json({ event: "terminal_closed", data: { kind: "gone" } }),
      "\x1b]resize:24,80",
      "[1,2]",
    ]) {
      expect(parseFrame(bad)).toBeNull();
    }
  });
});

describe("the run terminal's socket", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("opens on the page's own host with binary frames as ArrayBuffers", () => {
    const made: { url: string; binaryType: string }[] = [];
    vi.stubGlobal(
      "WebSocket",
      class {
        binaryType = "blob";
        constructor(readonly url: string) {
          made.push(this);
        }
      }
    );
    createRunTerminalApi(createHttp()).open("run 1/x");
    expect(made.map((w) => [w.url, w.binaryType])).toEqual([[`ws://${window.location.host}/ws/runs/run%201%2Fx/terminal`, "arraybuffer"]]);
  });
});
