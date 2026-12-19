/// <reference types="vite/client" />
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { A2UIEnvelope } from "./a2ui/A2UISurface";
import css from "./styles.css?raw";

// Issue #100: a turn belongs to the thread it was sent from, reopened threads keep their mode,
// and the composer is a multi-line textarea.

type Route = (init?: RequestInit) => Promise<Response>;

const json = (body: unknown, status = 200): Promise<Response> =>
  Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    })
  );

/** A response the test releases later, to hold a request in flight. */
function deferred(): { route: Route; release: (body: unknown, status?: number) => void } {
  let resolve: ((r: Response) => void) | null = null;
  const pending = new Promise<Response>((r) => {
    resolve = r;
  });
  return {
    route: () => pending,
    release: (body, status = 200) =>
      resolve!(
        new Response(JSON.stringify(body), {
          status,
          headers: { "Content-Type": "application/json" },
        })
      ),
  };
}

class FakeEventSource {
  static all: FakeEventSource[] = [];
  listeners: Record<string, ((ev: MessageEvent) => void)[]> = {};
  onerror: (() => void) | null = null;
  closed = false;
  constructor(public url: string) {
    FakeEventSource.all.push(this);
  }
  addEventListener(type: string, fn: (ev: MessageEvent) => void) {
    (this.listeners[type] ??= []).push(fn);
  }
  emit(type: string, data = "") {
    for (const fn of this.listeners[type] ?? []) fn({ data } as MessageEvent);
  }
  close() {
    this.closed = true;
  }
}

const frame = (surface: string, conv: string, seq: number, text: string): A2UIEnvelope => ({
  envelope_seq: seq,
  surface_id: surface,
  conversation_id: conv,
  message: {
    version: "1.0",
    updateComponents: {
      surfaceId: surface,
      components: [{ id: "m", component: "Text", props: { text } }],
    },
  },
});

const savedTurn = (surface: string, mode: string, prompt: string, text: string) => ({
  surface_id: surface,
  mode,
  prompt,
  envelope: frame(surface, "", 1, text),
});

const accepted = (conv: string, surface: string) =>
  json(
    {
      status: "accepted",
      conversation_id: conv,
      surface_id: surface,
      stream_url: `/api/a2ui/stream/${surface}`,
    },
    202
  );

const CONVERSATIONS = [
  { conversation_id: "conv_a", factory_id: null, mode: "plan_coding", title: "Thread A" },
  { conversation_id: "conv_b", factory_id: null, mode: "ask_genie", title: "Thread B" },
];

let routes: Record<string, Route>;
let requested: string[];
let posted: Array<Record<string, unknown>>;

function installBackend() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      requested.push(url);
      if (init?.method === "POST" && typeof init.body === "string") {
        posted.push(JSON.parse(init.body));
      }
      const route = routes[url];
      if (route) return route(init);
      if (url === "/api/me") return json({ csrf_token: "csrf", dev_mode: true });
      if (url === "/api/auth/status") return json({ auth_state: "RUNNING" });
      if (url === "/api/a2ui/conversations") return json({ conversations: CONVERSATIONS });
      return json({});
    })
  );
  vi.stubGlobal("EventSource", FakeEventSource);
}

const thread = () => document.querySelector(".codaf-thread")?.textContent ?? "";
const composer = () => screen.getByLabelText("Unified PartyFact Prompt") as HTMLTextAreaElement;
const historyButton = (title: string) =>
  within(screen.getByTestId("history-rail")).getByRole("button", { name: new RegExp(title) });
const highlighted = () =>
  [...screen.getByTestId("history-rail").querySelectorAll('[aria-current="true"]')].map(
    (el) => el.getAttribute("title")
  );
const lastStream = () => FakeEventSource.all[FakeEventSource.all.length - 1];

async function openChat() {
  render(<App />);
  await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));
  fireEvent.click(screen.getByRole("button", { name: "Chat" }));
  await waitFor(() => expect(historyButton("Thread A")).toBeTruthy());
}

async function openThread(title: string, expectText: string) {
  fireEvent.click(historyButton(title));
  await waitFor(() => expect(thread()).toContain(expectText));
}

function send(text: string) {
  fireEvent.change(composer(), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Submit" }));
}

describe("chat thread integrity (#100)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    FakeEventSource.all = [];
    requested = [];
    posted = [];
    routes = {
      "/api/a2ui/conversations/conv_a": () =>
        json({
          conversation_id: "conv_a",
          mode: "plan_coding",
          turns: [savedTurn("surf_a1", "plan_coding", "Plan alerts", "A first answer")],
        }),
      "/api/a2ui/conversations/conv_b": () =>
        json({
          conversation_id: "conv_b",
          mode: "ask_genie",
          turns: [savedTurn("surf_b1", "ask_genie", "What is ARR?", "B answer")],
        }),
    };
    installBackend();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("keeps a turn streaming in thread A out of thread B and shows it when A is reopened", async () => {
    routes["/api/a2ui/turn"] = () => accepted("conv_a", "surf_live");
    await openChat();
    await openThread("Thread A", "A first answer");

    send("Only the API side");
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    const es = lastStream();
    await act(async () => es.emit("a2ui", JSON.stringify(frame("surf_live", "conv_a", 1, "A streaming"))));
    expect(thread()).toContain("A streaming");

    await openThread("Thread B", "B answer");
    const listLoads = requested.filter((u) => u === "/api/a2ui/conversations").length;
    await act(async () => {
      es.emit("a2ui", JSON.stringify(frame("surf_live", "conv_a", 2, "A final plan")));
      es.emit("end");
    });

    // Thread B is untouched: no A frames, no pending A turn, and B stays the selected thread
    expect(thread()).toContain("B answer");
    expect(thread()).not.toContain("A streaming");
    expect(thread()).not.toContain("A final plan");
    expect(screen.queryByLabelText("Running orchestrator")).toBeNull();
    expect(highlighted()).toEqual(["Thread B"]);
    expect(window.localStorage.getItem("codaf-active-conversation")).toBe("conv_b");
    // History still refreshes when A's turn finishes in the background
    await waitFor(() =>
      expect(requested.filter((u) => u === "/api/a2ui/conversations").length).toBeGreaterThan(
        listLoads
      )
    );

    // Back in A, the server copy includes the finished turn
    routes["/api/a2ui/conversations/conv_a"] = () =>
      json({
        conversation_id: "conv_a",
        mode: "plan_coding",
        turns: [
          savedTurn("surf_a1", "plan_coding", "Plan alerts", "A first answer"),
          savedTurn("surf_live", "plan_coding", "Only the API side", "A final plan"),
        ],
      });
    await openThread("Thread A", "A final plan");
    expect(highlighted()).toEqual(["Thread A"]);
    expect(thread().match(/A final plan/g)).toHaveLength(1);
  });

  it("resumes the live turn when its thread is reopened before it finishes", async () => {
    routes["/api/a2ui/turn"] = () => accepted("conv_a", "surf_live");
    await openChat();
    await openThread("Thread A", "A first answer");
    send("Only the API side");
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    const es = lastStream();
    await act(async () => es.emit("a2ui", JSON.stringify(frame("surf_live", "conv_a", 1, "A streaming"))));

    await openThread("Thread B", "B answer");
    await act(async () => es.emit("a2ui", JSON.stringify(frame("surf_live", "conv_a", 2, "A step two"))));
    // The server has not saved the running turn yet; the live copy fills it in
    await openThread("Thread A", "A step two");
    expect(thread()).toContain("A first answer");

    await act(async () => {
      es.emit("a2ui", JSON.stringify(frame("surf_live", "conv_a", 3, "A final plan")));
      es.emit("end");
    });
    expect(thread()).toContain("A final plan");
    expect(thread()).not.toContain("A step two");
    expect(highlighted()).toEqual(["Thread A"]);
  });

  it("keeps a turn that finished while its thread was still loading", async () => {
    routes["/api/a2ui/turn"] = () => accepted("conv_a", "surf_live");
    await openChat();
    await openThread("Thread A", "A first answer");
    send("Only the API side");
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    const es = lastStream();
    await openThread("Thread B", "B answer");

    // Reopen A: its GET read the table just before the finished turn was saved
    const staleA = deferred();
    routes["/api/a2ui/conversations/conv_a"] = staleA.route;
    fireEvent.click(historyButton("Thread A"));
    await act(async () => {
      es.emit("a2ui", JSON.stringify(frame("surf_live", "conv_a", 1, "A final plan")));
      es.emit("end");
    });
    await act(async () => {
      staleA.release({
        conversation_id: "conv_a",
        mode: "plan_coding",
        turns: [savedTurn("surf_a1", "plan_coding", "Plan alerts", "A first answer")],
      });
    });

    await waitFor(() => expect(thread()).toContain("A final plan"));
    expect(thread()).toContain("A first answer");
    expect(highlighted()).toEqual(["Thread A"]);
  });

  it("lists a new thread in History as soon as its first frame streams", async () => {
    routes["/api/a2ui/turn"] = () => accepted("conv_new", "surf_new");
    await openChat();
    send("Brand new question");
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    const listLoads = requested.filter((u) => u === "/api/a2ui/conversations").length;

    await act(async () => {
      lastStream().emit("a2ui", JSON.stringify(frame("surf_new", "conv_new", 1, "Thinking")));
    });
    expect(requested.filter((u) => u === "/api/a2ui/conversations").length).toBe(listLoads + 1);
    // Later frames of the same turn do not refetch History
    await act(async () => {
      lastStream().emit("a2ui", JSON.stringify(frame("surf_new", "conv_new", 2, "Still thinking")));
    });
    expect(requested.filter((u) => u === "/api/a2ui/conversations").length).toBe(listLoads + 1);
  });

  it("keeps a restored thread's history when a reply is sent before the restore lands", async () => {
    window.localStorage.setItem("codaf-active-conversation", "conv_a");
    const restoreA = deferred();
    routes["/api/a2ui/conversations/conv_a"] = restoreA.route;
    routes["/api/a2ui/turn"] = () => accepted("conv_a", "surf_live");
    await openChat();
    await waitFor(() => expect(requested).toContain("/api/a2ui/conversations/conv_a"));

    send("Follow-up question");
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    expect(posted[0].conversation_id).toBe("conv_a");
    await act(async () => {
      lastStream().emit("a2ui", JSON.stringify(frame("surf_live", "conv_a", 1, "Follow-up answer")));
    });
    await act(async () => {
      restoreA.release({
        conversation_id: "conv_a",
        mode: "plan_coding",
        turns: [savedTurn("surf_a1", "plan_coding", "Plan alerts", "A first answer")],
      });
    });

    await waitFor(() => expect(thread()).toContain("A first answer"));
    expect(thread()).toContain("Follow-up answer");
    expect(highlighted()).toEqual(["Thread A"]);
  });

  it("lets New Thread leave a running turn in its own conversation", async () => {
    routes["/api/a2ui/turn"] = () => accepted("conv_a", "surf_live");
    await openChat();
    await openThread("Thread A", "A first answer");
    send("Only the API side");
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    const es = lastStream();

    const newThread = screen.getByTestId("new-thread-btn") as HTMLButtonElement;
    expect(newThread.disabled).toBe(false);
    fireEvent.click(newThread);
    await act(async () => {
      es.emit("a2ui", JSON.stringify(frame("surf_live", "conv_a", 1, "A final plan")));
      es.emit("end");
    });

    expect(es.closed).toBe(true);
    expect(document.querySelector(".codaf-thread")).toBeNull();
    expect(screen.getByText("Start a conversation")).toBeTruthy();
    expect(highlighted()).toEqual([]);
    expect(window.localStorage.getItem("codaf-active-conversation")).toBeNull();
  });

  it("never lets a fresh thread's first turn claim the thread the user switched to", async () => {
    const turn = deferred();
    routes["/api/a2ui/turn"] = turn.route;
    await openChat();
    send("Brand new question");
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0].conversation_id).toBeNull();

    await openThread("Thread B", "B answer");
    await act(async () => {
      turn.release(
        {
          status: "accepted",
          conversation_id: "conv_new",
          surface_id: "surf_new",
          stream_url: "/api/a2ui/stream/surf_new",
        },
        202
      );
    });
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    await act(async () => {
      lastStream().emit("a2ui", JSON.stringify(frame("surf_new", "conv_new", 1, "New answer")));
      lastStream().emit("end");
    });

    expect(thread()).toContain("B answer");
    expect(thread()).not.toContain("New answer");
    expect(highlighted()).toEqual(["Thread B"]);
    expect(window.localStorage.getItem("codaf-active-conversation")).toBe("conv_b");
  });

  it("shows the last History click even when an earlier thread loads later", async () => {
    const slowA = deferred();
    routes["/api/a2ui/conversations/conv_a"] = slowA.route;
    await openChat();
    fireEvent.click(historyButton("Thread A"));
    await openThread("Thread B", "B answer");
    await act(async () => {
      slowA.release({
        conversation_id: "conv_a",
        mode: "plan_coding",
        turns: [savedTurn("surf_a1", "plan_coding", "Plan alerts", "A first answer")],
      });
    });

    expect(thread()).toContain("B answer");
    expect(thread()).not.toContain("A first answer");
    expect(highlighted()).toEqual(["Thread B"]);
  });

  it("restores the composer mode from the thread's last turn", async () => {
    // A thread that went Genie -> Plan (conversation mode written before the fix)
    routes["/api/a2ui/conversations/conv_b"] = () =>
      json({
        conversation_id: "conv_b",
        mode: "ask_genie",
        turns: [
          savedTurn("surf_b1", "ask_genie", "What is ARR?", "B answer"),
          savedTurn("surf_b2", "plan_coding", "Plan an ARR alert", "B plan"),
        ],
      });
    routes["/api/a2ui/conversations/conv_a"] = () =>
      json({ conversation_id: "conv_a", mode: "plan_coding", turns: [] });
    await openChat();
    const planButton = () => screen.getByRole("button", { name: "Plan Coding Task" });

    await openThread("Thread B", "B plan");
    expect(planButton().getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Ask Genie (Non-Code)" }));
    expect(planButton().getAttribute("aria-pressed")).toBe("false");
    // No turns yet: fall back to the conversation's own mode
    fireEvent.click(historyButton("Thread A"));
    await waitFor(() => expect(planButton().getAttribute("aria-pressed")).toBe("true"));
  });
});

describe("multi-line chat composer (#100)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    FakeEventSource.all = [];
    requested = [];
    posted = [];
    routes = { "/api/a2ui/turn": () => accepted("conv_ml", "surf_ml") };
    installBackend();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("keeps pasted newlines, inserts one on Shift+Enter and submits on Enter", async () => {
    await openChat();
    const box = composer();
    expect(box.tagName).toBe("TEXTAREA");

    const pasted = "Add webhook alerts\n- retry 3x\n- page on-call";
    fireEvent.change(box, { target: { value: pasted } });
    expect(composer().value).toBe(pasted);

    // Shift+Enter keeps the browser's newline; an IME composition Enter is not a submit
    expect(fireEvent.keyDown(box, { key: "Enter", shiftKey: true })).toBe(true);
    expect(fireEvent.keyDown(box, { key: "Enter", isComposing: true })).toBe(true);
    expect(posted).toHaveLength(0);

    expect(fireEvent.keyDown(box, { key: "Enter" })).toBe(false);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0].prompt).toBe(pasted);
    expect(composer().value).toBe("");

    // The sent prompt keeps its line breaks in the thread too
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    await act(async () => {
      lastStream().emit("a2ui", JSON.stringify(frame("surf_ml", "conv_ml", 1, "Planned")));
      lastStream().emit("end");
    });
    const sent = document.querySelector(".codaf-turn-prompt > span:last-child")!;
    expect(sent.querySelectorAll("br")).toHaveLength(2);
    expect(sent.textContent).toBe(pasted.replace(/\n/g, ""));
  });

  it("styles the composer textarea: no resize grip, six rows at most", () => {
    const rule = /\.codaf-chat-composer textarea\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(rule).toMatch(/resize:\s*none/);
    expect(rule).toMatch(/max-height:\s*calc\(6 \*/);
    expect(rule).toMatch(/overflow-y:\s*auto/);
  });
});
