import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const NEEDS_HUMAN_ITEM = {
  kind: "needs_human",
  id: "run-h",
  run_id: "run-h",
  factory_id: "codaf-demo",
  issue_number: 3,
  summary: "Gate failed",
};

const RUNS = [
  {
    run_id: "run-other",
    factory_id: "codaf-demo",
    issue_number: 9,
    attempt: 1,
    target: "in_app",
    state: "running",
    title: "Another ticket",
  },
  {
    run_id: "run-h",
    factory_id: "codaf-demo",
    issue_number: 3,
    attempt: 2,
    target: "sandbox",
    state: "needs_human",
    title: "Wire pool min/max CU from env",
    summary: "Gate check 4/6 failed: secret-scan flagged tests/fixtures/dsn.txt",
    report_json: { gate: { secret_scan: "FAILED" } },
    last_event_at: new Date().toISOString(),
  },
];

const FACTORY = {
  factory_id: "codaf-demo",
  name: "CoDAF Demo Factory",
  config_version: 1,
  config: { intent: "Ship PRs", repo: "datasciencemonkey/codaf", execution_target: "in_app" },
};

const SSE_BODY = [
  ": keepalive",
  "",
  "id: f:1",
  "event: run_event",
  'data: {"type":"assistant","text":"Analyzing Lakebase schema..."}',
  "",
  "event: end",
  'data: {"run_id":"run-h","state":"needs_human"}',
  "",
].join("\n");

function stubBackend() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/me") return Promise.resolve(json({ csrf_token: "csrf", dev_mode: true }));
      if (url === "/api/auth/status") return Promise.resolve(json({ auth_state: "RUNNING" }));
      if (url === "/api/attention") return Promise.resolve(json({ items: [NEEDS_HUMAN_ITEM] }));
      if (url === "/api/factories") return Promise.resolve(json({ factories: [FACTORY] }));
      if (url === "/api/runs") return Promise.resolve(json({ runs: RUNS }));
      if (url === "/api/runs/run-h/stream") {
        return Promise.resolve(
          new Response(SSE_BODY, { headers: { "Content-Type": "text/event-stream" } })
        );
      }
      return Promise.resolve(json({}));
    })
  );
}

class FakeEventSource {
  static last: FakeEventSource | null = null;
  listeners: Record<string, ((ev: MessageEvent) => void)[]> = {};
  onerror: (() => void) | null = null;
  closed = false;
  constructor(public url: string) {
    FakeEventSource.last = this;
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

async function renderLive() {
  render(<App />);
  await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));
}

const card = (runId: string) => screen.getByTestId(`run-${runId}`);

describe("Run triage wiring in App (#101)", () => {
  const scrollIntoView = vi.fn();

  beforeEach(() => {
    scrollIntoView.mockClear();
    Element.prototype.scrollIntoView = scrollIntoView;
    stubBackend();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    FakeEventSource.last = null;
    window.localStorage.clear();
    window.history.replaceState(null, "", "#attention");
  });

  it("Inspect Stream lands on the run card with its readable transcript inline", async () => {
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: "Inspect Stream" }));

    await waitFor(() => expect(within(card("run-h")).getByTestId("run-sse-transcript")).toBeTruthy());
    const transcript = within(card("run-h")).getByTestId("run-sse-transcript");
    await waitFor(() =>
      expect(within(transcript).getAllByRole("listitem")[0].textContent).toBe(
        "assistant · Analyzing Lakebase schema..."
      )
    );
    expect(within(transcript).getByRole("status").textContent).toBe("Ended (needs_human)");

    // The card explains itself and is scrolled into view + focused rather than leaving scrollY=0
    expect(card("run-h").textContent).toContain("CoDAF Demo Factory #3: Wire pool min/max CU from env");
    expect(within(card("run-h")).getByTestId("run-summary-run-h").textContent).toContain(
      "Gate check 4/6 failed"
    );
    expect(scrollIntoView.mock.contexts).toContain(card("run-h"));
    expect(document.activeElement).toBe(within(card("run-h")).getByRole("heading"));
    expect(card("run-other").contains(transcript)).toBe(false);
  });

  it("streams over EventSource: Live while open, Ended (<state>) on the end frame", async () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    fireEvent.click(within(card("run-h")).getByRole("button", { name: "View transcript" }));

    await waitFor(() => expect(FakeEventSource.last?.url).toBe("/api/runs/run-h/stream"));
    const chip = () => within(screen.getByTestId("run-sse-transcript")).getByRole("status");
    expect(chip().textContent).toBe("Live");

    await act(async () => {
      FakeEventSource.last!.emit("run_event", '{"type":"assistant","text":"Running pytest -q"}');
      FakeEventSource.last!.emit("end", '{"run_id":"run-h","state":"needs_human"}');
    });
    expect(chip().textContent).toBe("Ended (needs_human)");
    expect(FakeEventSource.last!.closed).toBe(true);
    expect(screen.getByTestId("run-sse-transcript").textContent).toContain(
      "assistant · Running pytest -q"
    );
  });

  it("Hide transcript closes the stream and removes the panel", async () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    fireEvent.click(within(card("run-other")).getByRole("button", { name: "View transcript" }));
    await waitFor(() => expect(FakeEventSource.last).not.toBeNull());
    const es = FakeEventSource.last!;

    fireEvent.click(within(card("run-other")).getByRole("button", { name: "Hide transcript" }));
    expect(es.closed).toBe(true);
    expect(screen.queryByTestId("run-sse-transcript")).toBeNull();
    expect(within(card("run-other")).getByRole("button", { name: "View transcript" })).toBeTruthy();
  });
});
