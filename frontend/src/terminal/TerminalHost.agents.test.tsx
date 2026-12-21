import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TerminalHost } from "./TerminalHost";

// Issue #120: the Browser Terminal bar follows background agent provisioning by itself. Re-pointed
// from the retired workstation at TerminalHost in S9 (#249; Floorplan spec §3.4).

interface FakeResponse {
  ok: boolean;
  status: number;
  json: () => Promise<unknown>;
}

const respond = (body: unknown, status = 200): Promise<FakeResponse> =>
  Promise.resolve({ ok: status >= 200 && status < 300, status, json: async () => body });

const components = (ready: boolean) => ({
  ug: { ready: true },
  databricks_cli: { ready: true },
  claude: { ready: true },
  codex: { ready },
  configured: { ready },
  bearer: { ready: true },
});

let ugStatus: Record<string, unknown>;
let statusCalls: number;

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("terminal coding agents status polling (#120)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    statusCalls = 0;
    ugStatus = {
      phase: "provisioning",
      step: "Installing Codex",
      installing: true,
      installed: true,
      configured: false,
      components: components(false),
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/me") return respond({ csrf_token: "csrf", dev_mode: true });
        if (url === "/api/terminal/ug/status") {
          statusCalls += 1;
          return respond(ugStatus);
        }
        if (url === "/api/terminal/sessions") return respond({ sessions: [], max_sessions: 2 });
        return respond({});
      })
    );
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("polls while provisioning, flips to Ready with launch chips, then backs off to 60 s", async () => {
    render(<TerminalHost />);
    await advance(50);
    expect(screen.getByTestId("terminal-ug-status-pill").textContent).toContain(
      "Setting up coding agents"
    );

    ugStatus = {
      phase: "ready",
      installed: true,
      configured: true,
      installing: false,
      components: components(true),
    };
    await advance(3_000);
    expect(screen.getByTestId("terminal-ug-status-pill").textContent).toContain("Ready");
    expect(screen.getByRole("button", { name: /^Launch claude/i })).toBeTruthy();

    const settled = statusCalls;
    await advance(10_000);
    expect(statusCalls).toBe(settled);
    // #126: Ready keeps being re-read (gently), so a lapsed bearer can't keep reading Ready
    await advance(50_500);
    expect(statusCalls).toBe(settled + 1);
  });

  it("backs off to a slow poll while only waiting for the owner's Databricks session", async () => {
    ugStatus = {
      phase: "awaiting_bearer",
      installed: true,
      configured: false,
      installing: false,
      components: components(false),
    };
    render(<TerminalHost />);
    await advance(50);
    const start = statusCalls;
    await advance(9_000);
    expect(statusCalls).toBe(start);
    await advance(6_500);
    expect(statusCalls).toBe(start + 1);
  });
});
