import { describe, expect, it } from "vitest";
import type { A2UIEnvelope } from "../a2ui/A2UISurface";
import { createConversationApi } from "./conversation";
import { createHttp, type Transport } from "./http";
import type { TurnView } from "./views";

// Floorplan S2 (#210): the agent panel's turn writes and its turn stream. The panel sees only
// `TurnView` updates, whether the backend streams today's `a2ui` envelopes or the contract's
// `turn` frames (shared/events.schema.json).

const envelope = (seq: number, text: string): A2UIEnvelope => ({
  envelope_seq: seq,
  surface_id: "surf_1",
  conversation_id: "conv_1",
  message: {
    version: "1.0",
    updateComponents: { surfaceId: "surf_1", components: [{ id: "t", component: "Text", props: { text } }] },
  },
});

class StubStream {
  onerror: ((e: Event) => void) | null = null;
  closed = false;
  private listeners = new Map<string, ((e: MessageEvent) => void)[]>();
  constructor(readonly url: string) {}
  addEventListener(type: string, fn: (e: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  emit(type: string, data: unknown) {
    for (const fn of this.listeners.get(type) ?? []) fn(new MessageEvent(type, { data: JSON.stringify(data) }));
  }
  close() {
    this.closed = true;
  }
}

function stubTransport(reply: { status: number; body: unknown }) {
  const sent: { url: string; init?: RequestInit }[] = [];
  const streams: StubStream[] = [];
  const transport: Transport = {
    fetch: async (url, init) => {
      sent.push({ url, init });
      return new Response(JSON.stringify(reply.body), { status: reply.status });
    },
    openStream: (url) => {
      const es = new StubStream(url);
      streams.push(es);
      return es as unknown as EventSource;
    },
  };
  return { api: createConversationApi(createHttp(transport)), sent, streams };
}

describe("conversation api: the agent panel's turns", () => {
  it("sends the owner's message in plan_coding to their conversation and names the reply's turn", async () => {
    const accepted = stubTransport({
      status: 202,
      body: { status: "accepted", conversation_id: "conv_1", surface_id: "surf_9", stream_url: "/api/a2ui/stream/surf_9" },
    });
    const reply = await accepted.api.sendOwnerTurn("validate acme/connector: check the User-Agent", "conv_1", "csrf-1");
    expect(reply).toEqual({ ok: true, status: 202, data: { turnId: "surf_9", conversationId: "conv_1", surface: null } });
    const { url, init } = accepted.sent[0];
    expect(url).toBe("/api/a2ui/turn");
    expect(new Headers(init?.headers).get("X-CoDAF-CSRF")).toBe("csrf-1");
    // No mode toggle on the Floor: plan_coding until Genie is the agent's tool, never a factory
    expect(JSON.parse(String(init?.body))).toEqual({
      mode: "plan_coding",
      prompt: "validate acme/connector: check the User-Agent",
      factory_id: null,
      conversation_id: "conv_1",
    });

    // Without a main agent the backend answers at once with the finished card
    const answered = stubTransport({ status: 200, body: envelope(1, "Drafting coding tickets") });
    const done = await answered.api.sendOwnerTurn("hi", null, "csrf-1");
    expect(done.ok && done.data).toEqual({ turnId: "surf_1", conversationId: "conv_1", surface: envelope(1, "Drafting coding tickets") });
  });

  it("turns either stream into TurnView updates, and says when it dropped", () => {
    const { api, streams } = stubTransport({ status: 200, body: {} });
    const updates: Partial<TurnView>[] = [];
    const ends: boolean[] = [];
    api.streamTurn("surf_1", (u) => updates.push(u), (dropped) => ends.push(dropped));
    const legacy = streams[0];
    expect(legacy.url).toBe("/api/a2ui/stream/surf_1");
    legacy.emit("a2ui", envelope(2, "Second"));
    legacy.emit("a2ui", envelope(1, "First, late"));
    legacy.emit("a2ui", { not: "an envelope" });
    legacy.emit("end", { surface_id: "surf_1" });
    // A late frame never rewinds the reply; a malformed one is dropped
    expect(updates).toEqual([{ surface: envelope(2, "Second"), status: "streaming" }, { status: "done" }]);
    expect(ends).toEqual([false]);
    expect(legacy.closed).toBe(true);

    // The contract's own frame carries the turn: the step label, the runs, the approvals. It is
    // untrusted too: only the fields a reply may change, each of the right type, get through
    updates.length = 0;
    api.streamTurn("surf_2", (u) => updates.push(u), (dropped) => ends.push(dropped));
    streams[1].emit("turn", {
      turn_id: "other", role: "owner", text: "spoofed", status: "streaming", activity: "Asking Genie",
      approval_ids: null, run_ids: ["run_1", 5], started_at: "2026-12-21T15:00:00Z",
    });
    streams[1].emit("turn", { status: "done", activity: null, run_ids: ["run_1"], surface: { not: "an envelope" } });
    expect(updates).toEqual([
      { status: "streaming", activity: "Asking Genie", started_at: "2026-12-21T15:00:00Z" },
      { status: "done", activity: null, run_ids: ["run_1"] },
    ]);
    expect(ends).toEqual([false, false]);

    // A blip the browser is reconnecting from (Last-Event-ID resumes it) is not yet a drop
    const stop = api.streamTurn("surf_3", () => {}, (dropped) => ends.push(dropped));
    const flaky = streams[2] as StubStream & { readyState: number };
    flaky.readyState = 0;
    flaky.onerror?.(new Event("error"));
    flaky.onerror?.(new Event("error"));
    expect(ends).toEqual([false, false]);
    flaky.onerror?.(new Event("error"));
    expect(ends).toEqual([false, false, true]);
    stop();
    expect(flaky.closed).toBe(true);
  });
});
