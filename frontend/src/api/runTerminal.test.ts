import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttp } from "./http";
import { createRunTerminalApi, parseFrame } from "./runTerminal";

// Open terminal's wire (design 2026-12-23 must-have 7): binary frames are the pane's bytes, text
// frames typed JSON control. Agent output is untrusted, so a frame the panel can't read is
// dropped, never shown or guessed at.

const json = (v: unknown) => JSON.stringify(v);

describe("the run terminal's frames", () => {
  it("reads the pane's bytes and the relay's typed control frames, and drops anything else", () => {
    expect(parseFrame(new Uint8Array([104, 105]).buffer)).toEqual({ type: "data", bytes: new Uint8Array([104, 105]) });
    expect(
      parseFrame(json({ type: "hello", path: "sandbox_bridge", cols: 120, rows: 40, sandbox_id: "pf-run-r1-0a1b2c3d4e", shared: true }))
    ).toEqual({ type: "hello", path: "sandbox_bridge", cols: 120, rows: 40, sandboxId: "pf-run-r1-0a1b2c3d4e", shared: true });
    // An unknown path is Omni's; a missing size is the pane's default; a missing id is null
    expect(parseFrame(json({ type: "hello" }))).toEqual({ type: "hello", path: "omni_attach", cols: 80, rows: 24, sandboxId: null, shared: false });
    expect(parseFrame(json({ type: "status", status: "exited" }))).toEqual({ type: "status", status: "exited" });
    expect(parseFrame(json({ type: "resize", cols: 100, rows: 30 }))).toEqual({ type: "resize", cols: 100, rows: 30 });
    expect(parseFrame(json({ type: "reseed" }))).toEqual({ type: "reseed" });
    expect(parseFrame(json({ type: "ping" }))).toEqual({ type: "ping" });
    // Out of the PTY's 1-500 range, a status it doesn't know, Omnigent's own frames, not JSON
    for (const bad of [
      json({ type: "resize", cols: 0, rows: 30 }),
      json({ type: "resize", cols: 9000, rows: 30 }),
      json({ type: "status", status: "pwned" }),
      json({ type: "tmux-replies", data: "x" }),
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
