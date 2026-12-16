import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Issue #107: one truthful worker signal across the sidebar pill, topology hub and launch notices.

type Handler = () => Response | Promise<Response>;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const TICKET = {
  kind: "ticket_approval",
  id: "codaf-demo#95",
  factory_id: "codaf-demo",
  issue_number: 95,
  title: "Finish delivery loop in browser",
  est_usd: 4.5,
  body_hash: "hash-95",
  paths: ["backend/**"],
  depends_on: [],
};

const NEEDS_HUMAN = {
  kind: "needs_human",
  id: "run-h",
  run_id: "run-h",
  factory_id: "codaf-demo",
  issue_number: 3,
  summary: "Gate failed",
};

const OFFLINE = { paused: false, is_leader: true, epoch: 3, online: false, heartbeat_age_seconds: 540 };
const ONLINE = { paused: false, is_leader: true, epoch: 3, online: true, heartbeat_age_seconds: 4 };
const UNKNOWN = { paused: false, is_leader: false, epoch: null, online: null, heartbeat_age_seconds: null };

const APPROVED = {
  factory_id: "codaf-demo",
  issue_number: 95,
  approved_body_hash: "hash-95",
  launch_status: "queued_for_gate",
  run_id: "run_abc123",
  run_state: "queued",
  already_active: false,
};

let workerStatus: Record<string, unknown>;

function stubBackend(attention: unknown[] = [TICKET], routes: Record<string, Handler> = {}) {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const custom = routes[`${init?.method ?? "GET"} ${url}`];
      if (custom) return Promise.resolve().then(custom);
      if (url === "/api/me") return Promise.resolve(json({ csrf_token: "csrf", dev_mode: true }));
      if (url === "/api/auth/status") return Promise.resolve(json({ auth_state: "RUNNING" }));
      if (url === "/api/attention") {
        return Promise.resolve(json({ items: attention, worker_paused: workerStatus.paused }));
      }
      if (url === "/api/worker/status") return Promise.resolve(json(workerStatus));
      if (url === "/api/runs") return Promise.resolve(json({ runs: [] }));
      return Promise.resolve(json({}));
    })
  );
}

const workerPill = () => {
  const pill = Array.from(screen.getByTestId("status-bar").querySelectorAll(".codaf-pill")).find(
    (el) => el.textContent?.startsWith("Worker:")
  );
  if (!pill) throw new Error("Worker pill not rendered");
  return pill as HTMLElement;
};
const hubDetail = () => screen.getByTestId("fabric-node-hub").textContent;
const banner = () => screen.getByTestId("action-banner");

async function renderLive() {
  render(<App />);
  await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));
}

describe("one truthful worker signal (#107)", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    window.localStorage.clear();
    window.history.replaceState(null, "", "#attention");
  });

  it("says Worker: OFFLINE in warn tone, with the heartbeat age, and the hub agrees", async () => {
    workerStatus = OFFLINE;
    stubBackend();
    await renderLive();

    await waitFor(() => expect(workerPill().textContent).toBe("Worker: OFFLINE"));
    expect(workerPill().className).toContain("is-warn");
    expect(workerPill().getAttribute("title")).toBe(
      "Factory worker heartbeat is 9 min old — queued runs will not start"
    );
    expect(hubDetail()).toBe("Control PlaneWorker offline");
    expect(screen.getByTestId("fabric-node-hub").className).toContain("is-warn");
    expect(screen.getByTestId("factory-topology").dataset.flow).toBe("paused");
  });

  it("scales the tooltip age to hours like the Attention Queue card", async () => {
    workerStatus = { ...OFFLINE, heartbeat_age_seconds: 5 * 3600 + 180 };
    stubBackend();
    await renderLive();

    await waitFor(() =>
      expect(workerPill().getAttribute("title")).toBe(
        "Factory worker heartbeat is 5 h old — queued runs will not start"
      )
    );
  });

  it("lets an owner pause outrank a stale heartbeat on the pill and the hub", async () => {
    workerStatus = { ...OFFLINE, paused: true };
    stubBackend();
    await renderLive();

    await waitFor(() => expect(workerPill().textContent).toBe("Worker: PAUSED"));
    expect(workerPill().className).toContain("is-warn");
    expect(hubDetail()).toBe("Control PlaneWorker paused");
  });

  it("never raises a false OFFLINE alarm on a fresh install with no heartbeat yet", async () => {
    workerStatus = UNKNOWN;
    stubBackend();
    await renderLive();

    await waitFor(() => expect(workerPill().textContent).toBe("Worker: ACTIVE"));
    expect(workerPill().className).toContain("is-ok");
    expect(hubDetail()).toBe("Control PlaneWorker active");
    expect(screen.getByTestId("factory-topology").dataset.flow).toBe("live");
  });

  it("flips OFFLINE and back on the background poll, without a manual refresh", async () => {
    vi.useFakeTimers();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
    const advance = (ms: number) =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
      });
    try {
      workerStatus = ONLINE;
      stubBackend();
      render(<App />);
      await advance(50);
      expect(workerPill().textContent).toBe("Worker: ACTIVE");

      workerStatus = OFFLINE;
      await advance(15_000);
      expect(workerPill().textContent).toBe("Worker: OFFLINE");
      expect(hubDetail()).toBe("Control PlaneWorker offline");

      workerStatus = ONLINE;
      await advance(15_000);
      expect(workerPill().textContent).toBe("Worker: ACTIVE");
      expect(hubDetail()).toBe("Control PlaneWorker active");
    } finally {
      delete (document as unknown as Record<string, unknown>).visibilityState;
    }
  });

  it("warns that an approved run waits for the offline worker", async () => {
    workerStatus = OFFLINE;
    stubBackend([TICKET], { "POST /api/tickets/codaf-demo/95/approve": () => json(APPROVED) });
    await renderLive();
    await waitFor(() => expect(workerPill().textContent).toBe("Worker: OFFLINE"));

    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));

    await waitFor(() =>
      expect(banner().textContent).toBe(
        "Approved #95 — run run_abc123 queued, but the factory worker is offline " +
          "(heartbeat 9 min old); it starts when the worker is back."
      )
    );
    expect(banner().dataset.tone).toBe("warn");
  });

  it("keeps the plain success notice while the worker is online or not yet known", async () => {
    for (const status of [ONLINE, UNKNOWN]) {
      workerStatus = status;
      stubBackend([TICKET], { "POST /api/tickets/codaf-demo/95/approve": () => json(APPROVED) });
      const { unmount } = render(<App />);
      await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));

      fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));

      await waitFor(() =>
        expect(banner().textContent).toBe("Approved #95 — run run_abc123 queued for the 6-check Gate")
      );
      expect(banner().dataset.tone).toBe("ok");
      unmount();
    }
  });

  it("warns that an approved run waits for a paused worker to resume", async () => {
    workerStatus = { ...ONLINE, paused: true };
    stubBackend([TICKET], { "POST /api/tickets/codaf-demo/95/approve": () => json(APPROVED) });
    await renderLive();
    await waitFor(() => expect(workerPill().textContent).toBe("Worker: PAUSED"));

    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));

    await waitFor(() =>
      expect(banner().textContent).toBe(
        "Approved #95 — run run_abc123 queued, but the worker is paused; " +
          "it starts when you resume the worker."
      )
    );
    expect(banner().dataset.tone).toBe("warn");
  });

  it("does not claim a fresh launch for an already-active run on an offline worker", async () => {
    workerStatus = OFFLINE;
    stubBackend([TICKET], {
      "POST /api/tickets/codaf-demo/95/approve": () =>
        json({ ...APPROVED, run_id: "run_live", run_state: "running", already_active: true }),
    });
    await renderLive();
    await waitFor(() => expect(workerPill().textContent).toBe("Worker: OFFLINE"));

    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));

    await waitFor(() =>
      expect(banner().textContent).toBe(
        "Approved #95 — run run_live is already running (no duplicate launched), but the " +
          "factory worker is offline (heartbeat 9 min old)."
      )
    );
    expect(banner().dataset.tone).toBe("warn");
  });

  it("warns that a retried run waits for the offline worker", async () => {
    workerStatus = OFFLINE;
    stubBackend([NEEDS_HUMAN], {
      "POST /api/runs/run-h/retry": () =>
        json({ run_id: "run_r2", parent_run_id: "run-h", attempt: 2 }),
    });
    await renderLive();
    await waitFor(() => expect(workerPill().textContent).toBe("Worker: OFFLINE"));

    fireEvent.click(screen.getByRole("button", { name: "Retry Run" }));

    await waitFor(() =>
      expect(banner().textContent).toBe(
        "Queued retry run_r2 (attempt 2), but the factory worker is offline " +
          "(heartbeat 9 min old); it starts when the worker is back."
      )
    );
    expect(banner().dataset.tone).toBe("warn");
  });

  it("keeps the plain retry notice while the worker is online", async () => {
    workerStatus = ONLINE;
    stubBackend([NEEDS_HUMAN], {
      "POST /api/runs/run-h/retry": () =>
        json({ run_id: "run_r2", parent_run_id: "run-h", attempt: 2 }),
    });
    await renderLive();

    fireEvent.click(screen.getByRole("button", { name: "Retry Run" }));

    await waitFor(() => expect(banner().textContent).toBe("Queued retry run_r2 (attempt 2)"));
    expect(banner().dataset.tone).toBe("ok");
  });
});
