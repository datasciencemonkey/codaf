import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { AttentionItem } from "./components/AttentionQueue";

// Issue #96: a pinned CoDAF tab stays live without a manual Refresh and without losing drafts.

type Handler = () => Promise<FakeResponse>;

interface FakeResponse {
  ok: boolean;
  status: number;
  json: () => Promise<unknown>;
}

const respond = (body: unknown, status = 200): Promise<FakeResponse> =>
  Promise.resolve({ ok: status >= 200 && status < 300, status, json: async () => body });

const question = (id: string): AttentionItem => ({
  kind: "awaiting_input",
  id,
  run_id: id,
  factory_id: "codaf-demo",
  question: `Should ${id} retry the readiness probe?`,
});

const ticket: AttentionItem = {
  kind: "ticket_approval",
  id: "ticket:codaf-demo:1",
  factory_id: "codaf-demo",
  issue_number: 1,
  title: "Add Lakebase health metric",
  body_hash: "sha256:abc",
  paths: ["backend/"],
  depends_on: [],
};

let serverAttention: AttentionItem[];
let overrides: Record<string, Handler>;
let requested: string[];

function installFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      requested.push(url);
      const override = overrides[url];
      if (override) return override();
      if (url === "/api/me") return respond({ csrf_token: "csrf", dev_mode: true });
      if (url === "/api/auth/status") return respond({ auth_state: "RUNNING" });
      if (url === "/api/attention") return respond({ items: serverAttention, worker_paused: false });
      if (url === "/api/runs") return respond({ runs: [] });
      if (url === "/api/worker/status") return respond({ paused: false });
      return respond({});
    })
  );
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function attentionBadge(): string {
  const nav = screen.getByRole("button", { name: /Attention Queue/ });
  return nav.querySelector(".codaf-nav-count")?.textContent ?? "";
}

describe("pinned tab live refresh (#96)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    serverAttention = [question("run-a"), question("run-b"), ticket];
    overrides = {};
    requested = [];
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
    installFetch();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    delete (document as unknown as Record<string, unknown>).visibilityState;
    window.localStorage.clear();
  });

  it("refreshes the queue, badge and tab title every 15s without clobbering a typed answer", async () => {
    render(<App />);
    await advance(50);
    expect(attentionBadge()).toBe("3");
    expect(document.title).toBe("(3) CoDAF — CoDA Factory");

    const answer = screen.getByLabelText("Answer for run-a") as HTMLInputElement;
    fireEvent.change(answer, { target: { value: "Option A, retry 3x" } });

    // Another tab approves the ticket; this tab only polls the three cheap endpoints
    serverAttention = [question("run-a"), question("run-b")];
    requested = [];
    await advance(15_000);

    expect([...new Set(requested)].sort()).toEqual([
      "/api/attention",
      "/api/runs",
      "/api/worker/status",
    ]);
    expect(attentionBadge()).toBe("2");
    expect(screen.getByRole("heading", { name: "Attention Queue (2)" })).toBeTruthy();
    expect(document.title).toBe("(2) CoDAF — CoDA Factory");
    expect((screen.getByLabelText("Answer for run-a") as HTMLInputElement).value).toBe(
      "Option A, retry 3x"
    );

    serverAttention = [];
    await advance(15_000);
    expect(document.title).toBe("CoDAF — CoDA Factory");
  });

  it("shows a calm Reconnecting… chip on network or 5xx blips instead of an error page", async () => {
    render(<App />);
    await advance(50);
    expect(screen.queryByTestId("reconnecting-chip")).toBeNull();
    fireEvent.change(screen.getByLabelText("Answer for run-b"), {
      target: { value: "Fail fast" },
    });

    overrides["/api/attention"] = () => Promise.reject(new TypeError("Failed to fetch"));
    await advance(15_000);
    const chip = screen.getByTestId("reconnecting-chip");
    expect(chip.textContent).toContain("Reconnecting…");
    expect(chip.classList.contains("codaf-reconnecting-pill")).toBe(true);
    expect(chip.closest(".codaf-topbar-actions")).toBeTruthy();
    expect(screen.queryByTestId("load-error-banner")).toBeNull();
    expect(attentionBadge()).toBe("3");

    // Backed off to 30s: nothing at +15s, a 503 at +30s keeps the chip up
    overrides = { "/api/runs": () => respond({ detail: "upstream" }, 503) };
    requested = [];
    await advance(15_000);
    expect(requested).toEqual([]);
    await advance(15_000);
    expect(requested).toContain("/api/runs");
    expect(screen.getByTestId("reconnecting-chip")).toBeTruthy();

    // Recovery clears the chip and applies fresh data; the draft survived the whole outage
    overrides = {};
    serverAttention = [question("run-b")];
    await advance(60_000);
    expect(screen.queryByTestId("reconnecting-chip")).toBeNull();
    expect(attentionBadge()).toBe("1");
    expect((screen.getByLabelText("Answer for run-b") as HTMLInputElement).value).toBe("Fail fast");
    expect(screen.queryByTestId("load-error-banner")).toBeNull();
  });

  it("drops a background response that lands after a newer full refresh started", async () => {
    render(<App />);
    await advance(50);

    // The poll's attention request hangs while the user hits Refresh after an approval
    let releaseStale: (() => void) | null = null;
    overrides["/api/attention"] = () =>
      new Promise<FakeResponse>((resolve) => {
        const stale = [question("run-a"), question("run-b"), ticket];
        releaseStale = () => resolve({ ok: true, status: 200, json: async () => ({ items: stale }) });
      });
    await advance(15_000);
    expect(releaseStale).not.toBeNull();

    delete overrides["/api/attention"];
    serverAttention = [question("run-a")];
    fireEvent.click(screen.getByRole("button", { name: "Refresh state" }));
    await advance(50);
    expect(attentionBadge()).toBe("1");

    await act(async () => {
      releaseStale!();
    });
    await advance(50);
    expect(attentionBadge()).toBe("1");
    expect(document.title).toBe("(1) CoDAF — CoDA Factory");
  });
});
