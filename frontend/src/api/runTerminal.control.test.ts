// @vitest-environment node
import { describe, expect, it } from "vitest";
import eventsText from "../../../shared/events.schema.json?raw";
import { createHttp, type Transport } from "./http";
import { CONTROL_REASONS, createRunTerminalApi, inputFrame, isTerminalAnswer, parseFrame, toRelay } from "./runTerminal";

// Take control's wire (#350, PR #362): the relay's `terminal_control` frame (`TerminalControlView`
// in `shared/events.schema.json`, read here by hand as every live frame is), the browser's JSON
// control frames, input as binary frames, and the CSRF-checked ticket POST. Node, so the events
// schema outside `frontend/` can be read.

const json = (v: unknown) => JSON.stringify(v);

const control = {
  socket_id: "Zq3_socket-id-0123456789",
  mode: "control",
  can_take_control: false,
  blocked_reason: null,
  writer: "this",
  idle_drop_seconds: 300,
  shared_sandbox: true,
  turn: "busy",
  held_bytes: 6,
  held_preview: "fix it",
  pending_confirm: "interrupt",
  reason: "confirm_interrupt",
  message: "Ctrl-C interrupts the worker, and a second one exits Claude. Send it?",
};

describe("Take control's frames", () => {
  it("reads terminal_control as the events schema defines it, and drops one without a socket or mode", () => {
    const schema = JSON.parse(eventsText) as { $defs: Record<string, { properties: Record<string, { enum?: string[] }> }> };
    const view = schema.$defs.TerminalControlView.properties;
    // Every field the contract sends is read, and every reason it names is one this build knows
    expect(Object.keys(control).sort()).toEqual(Object.keys(view).sort());
    expect([...CONTROL_REASONS].sort()).toEqual([...(view.reason.enum ?? [])].sort());

    expect(parseFrame(json({ event: "terminal_control", data: control }))).toEqual({
      type: "control",
      control: {
        socketId: "Zq3_socket-id-0123456789",
        mode: "control",
        canTakeControl: false,
        blockedReason: null,
        writer: "this",
        idleDropSeconds: 300,
        sharedSandbox: true,
        turn: "busy",
        heldBytes: 6,
        heldPreview: "fix it",
        pendingConfirm: "interrupt",
        reason: "confirm_interrupt",
        message: "Ctrl-C interrupts the worker, and a second one exits Claude. Send it?",
      },
    });
    // A reason or turn this build doesn't know keeps the state; no socket or mode is no frame
    expect(parseFrame(json({ event: "terminal_control", data: { ...control, reason: "new", turn: "new" } }))).toMatchObject({
      control: { reason: null, turn: "unknown", mode: "control" },
    });
    expect(parseFrame(json({ event: "terminal_control", data: { ...control, socket_id: "" } }))).toBeNull();
    expect(parseFrame(json({ event: "terminal_control", data: { ...control, mode: "drive" } }))).toBeNull();
  });

  it("sends the relay JSON control frames, and input as binary", () => {
    const frames = [toRelay.takeControl("t1"), toRelay.handBack(), toRelay.interrupt(true), toRelay.interrupt(false), toRelay.discardHeld()];
    expect(frames.map((f) => JSON.parse(f))).toEqual([
      { type: "take_control", ticket: "t1" },
      { type: "hand_back" },
      { type: "confirm", action: "interrupt" },
      { type: "cancel", action: "interrupt" },
      { type: "discard_held" },
    ]);
    expect(new TextDecoder().decode(inputFrame("!ls\r"))).toBe("!ls\r");
    // The terminal's own answers and focus reports are not the owner's keys; arrows and Esc are
    for (const answer of ["\x1b[12;40R", "\x1b[?12;40R", "\x1b[?62;22c", "\x1b[0n", "\x1b]11;rgb:0b0b/2020/2626\x07", "\x1b[I", "\x1b[O\x1b[I"]) {
      expect(isTerminalAnswer(answer), JSON.stringify(answer)).toBe(true);
    }
    for (const key of ["\x1b", "\x1b[A", "a", "\r", "\x1b[Iand text", "\x03"]) expect(isTerminalAnswer(key), JSON.stringify(key)).toBe(false);
  });

  it("asks for a ticket with the socket's id and the CSRF header, and reads its reply", async () => {
    const seen: [string, RequestInit | undefined][] = [];
    const reply = { ticket: "secret-ticket", expires_at: "2026-12-24T00:00:30Z" };
    const transport: Transport = {
      fetch: async (input, init) => (seen.push([input, init]), new Response(JSON.stringify(reply), { status: 200 })),
      openStream: () => null,
    };
    const got = await createRunTerminalApi(createHttp(transport)).takeControl("run 1", "sock-1", "csrf-1");
    expect(got).toEqual({ ok: true, status: 200, data: reply });
    const [path, init] = seen[0];
    expect([path, init?.method, init?.body, new Headers(init?.headers).get("X-CoDAF-CSRF")]).toEqual([
      "/api/runs/run%201/terminal/control",
      "POST",
      JSON.stringify({ socket_id: "sock-1" }),
      "csrf-1",
    ]);
  });
});
