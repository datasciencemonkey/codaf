import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { STARTER_PROMPTS } from "./components/ChatStarterChips";

// Issue #114: the empty Chat offers one-tap starters. A tap sends the starter in the active
// mode, or, while another thread's turn is still running, fills and focuses the composer.

const starters = () => screen.getByTestId("chat-starters");
const starter = (text: string) => within(starters()).getByRole("button", { name: text });
const composer = () => screen.getByLabelText("Unified PartyFact Prompt") as HTMLTextAreaElement;
const turnPrompts = () =>
  [...document.querySelectorAll(".codaf-turn-prompt")].map((el) => el.textContent);

describe("Chat starter prompts in the empty state (#114)", () => {
  afterEach(() => {
    window.localStorage.clear();
  });

  it("sends an Ask Genie starter with one tap and then hides the starters", () => {
    render(<App initialAttention={[]} initialPreferences={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Chat" }));

    expect(screen.getByText("Start a conversation")).toBeTruthy();
    expect(within(starters()).getAllByRole("button").map((b) => b.textContent)).toEqual([
      ...STARTER_PROMPTS.ask_genie,
    ]);

    fireEvent.click(starter("What's on my calendar today?"));

    expect(turnPrompts()).toEqual(["Ask GenieWhat's on my calendar today?"]);
    expect(screen.queryByTestId("chat-starters")).toBeNull();
    expect(composer().value).toBe("");
  });

  it("follows the mode switch and sends a Plan Coding starter as a Plan Coding turn", () => {
    render(<App initialAttention={[]} initialPreferences={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Chat" }));
    fireEvent.click(screen.getByRole("button", { name: /Plan Coding Task/i }));

    expect(starters().dataset.mode).toBe("plan_coding");
    const task = STARTER_PROMPTS.plan_coding[0];
    fireEvent.click(starter(task));

    expect(turnPrompts()).toEqual([`Plan Coding${task}`]);
  });
});

// ---- Live mode: real fetch + SSE wiring, as in App.chatThreads.test.tsx ----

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

const json = (body: unknown, status = 200): Promise<Response> =>
  Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    })
  );

let turnPosts: Array<Record<string, unknown>>;

describe("Chat starter prompts against the live backend (#114)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    FakeEventSource.all = [];
    turnPosts = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/a2ui/turn" && init?.method === "POST") {
          turnPosts.push(JSON.parse(String(init.body)));
          return json(
            {
              status: "accepted",
              conversation_id: "conv_live",
              surface_id: "surf_live",
              stream_url: "/api/a2ui/stream/surf_live",
            },
            202
          );
        }
        if (url === "/api/me") return json({ csrf_token: "csrf", dev_mode: true });
        if (url === "/api/auth/status") return json({ auth_state: "RUNNING" });
        if (url === "/api/a2ui/conversations") return json({ conversations: [] });
        return json({});
      })
    );
    vi.stubGlobal("EventSource", FakeEventSource);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  async function openChat() {
    render(<App />);
    await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));
    fireEvent.click(screen.getByRole("button", { name: "Chat" }));
  }

  it("posts the tapped starter as a turn in the active mode", async () => {
    await openChat();
    fireEvent.click(starter("Summarize my recent Genie One workspace activity"));

    await waitFor(() => expect(turnPosts).toHaveLength(1));
    expect(turnPosts[0]).toMatchObject({
      mode: "ask_genie",
      prompt: "Summarize my recent Genie One workspace activity",
      conversation_id: null,
    });
  });

  it("fills and focuses the composer instead of sending while another thread's turn runs", async () => {
    await openChat();
    fireEvent.click(starter(STARTER_PROMPTS.ask_genie[0]));
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    const running = FakeEventSource.all[0];

    // Leave the running turn in its own thread; the fresh thread shows the starters again
    fireEvent.click(screen.getByTestId("new-thread-btn"));
    fireEvent.click(screen.getByRole("button", { name: /Plan Coding Task/i }));
    const task = STARTER_PROMPTS.plan_coding[2];
    fireEvent.click(starter(task));

    expect(composer().value).toBe(task);
    expect(document.activeElement).toBe(composer());
    expect(turnPosts).toHaveLength(1);
    expect(screen.queryByTestId("action-banner")).toBeNull();

    // The first turn still finishes in its own thread and never lands on this screen
    await act(async () => running.emit("end"));
    expect(document.querySelector(".codaf-thread")).toBeNull();
    expect(composer().value).toBe(task);
    expect(turnPosts).toHaveLength(1);
  });
});
