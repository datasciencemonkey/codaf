import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// #126: the bar keeps re-reading readiness while Ready, and the topology's Unity Gateway node
// says what the terminal says. #128: a disabled terminal offers no dead terminal actions.

interface FakeResponse {
  ok: boolean;
  status: number;
  json: () => Promise<unknown>;
}

const respond = (body: unknown, status = 200): Promise<FakeResponse> =>
  Promise.resolve({ ok: status >= 200 && status < 300, status, json: async () => body });

const ALL_READY = {
  ug: { ready: true },
  databricks_cli: { ready: true },
  claude: { ready: true },
  codex: { ready: true },
  configured: { ready: true },
  bearer: { ready: true },
};

let ugStatus: Record<string, unknown>;
let statusCalls: number;
let sessionPosts: number;

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function gatewayDetail(): string {
  const label = [...document.querySelectorAll(".codaf-fabric-label")].find((el) =>
    (el.textContent ?? "").includes("Unity Gateway")
  );
  return label?.querySelector(".codaf-fabric-label-detail")?.textContent ?? "";
}

describe("terminal truthful readiness in the app shell (#126, #128)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    window.location.hash = "#/terminal";
    statusCalls = 0;
    sessionPosts = 0;
    ugStatus = {
      phase: "ready",
      installed: true,
      configured: true,
      bearer_ready: true,
      components: ALL_READY,
    };
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/me") return respond({ csrf_token: "csrf", dev_mode: true });
        if (url === "/api/auth/status") return respond({ auth_state: "INTERACTIVE_OBO_ONLY" });
        if (url === "/api/terminal/ug/status") {
          statusCalls += 1;
          return respond(ugStatus);
        }
        if (url === "/api/terminal/sessions") {
          if (init?.method === "POST") sessionPosts += 1;
          return respond({ sessions: [], max_sessions: 2 });
        }
        return respond({});
      })
    );
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    window.location.hash = "";
    window.localStorage.clear();
  });

  it("re-polls every 60 s while Ready, so a lapsed session stops reading Ready", async () => {
    render(<App />);
    await advance(50);
    expect(screen.getByTestId("terminal-ug-status-pill").textContent).toBe("Ready · system.ai");
    const start = statusCalls;

    ugStatus = { ...ugStatus, phase: "awaiting_session", bearer_ready: false };
    await advance(59_000);
    expect(statusCalls).toBe(start);
    await advance(1_500);
    expect(statusCalls).toBe(start + 1);
    expect(screen.getByTestId("terminal-ug-status-pill").textContent).toBe(
      "Waiting for your session"
    );
  });

  it("keeps re-reading status when the first read failed, so 'Checking terminal' never sticks", async () => {
    let fail = true;
    const base = globalThis.fetch as unknown as (i: RequestInfo | URL, n?: RequestInit) => unknown;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input) === "/api/terminal/ug/status" && fail) {
          statusCalls += 1;
          return respond({ detail: "boom" }, 502);
        }
        return base(input, init);
      })
    );
    render(<App />);
    await advance(50);
    expect(gatewayDetail()).toBe("Checking terminal");
    fail = false;
    await advance(15_500);
    expect(gatewayDetail()).toBe("Ready · system.ai");
  });

  it("the topology's Unity Gateway node reads the terminal, not 'Connected (SSO OBO)'", async () => {
    ugStatus = { phase: "idle", installed: false, configured: false, components: {} };
    render(<App />);
    await advance(50);
    expect(gatewayDetail()).toBe("Coding agents not set up");
    expect(document.body.textContent).not.toMatch(/Unity Gateway\s*Connected/);
  });

  it("a disabled terminal offers no New Terminal Tab, in the view or the palette", async () => {
    ugStatus = { phase: "disabled", enabled: false, installed: false, configured: false };
    render(<App />);
    await advance(50);
    expect(screen.getByTestId("terminal-disabled")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /New Terminal Tab/i })).toBeNull();
    expect(gatewayDetail()).toBe("Terminal off");

    fireEvent.keyDown(window, { key: "k", metaKey: true });
    await advance(50);
    expect(screen.queryByText("Open New Terminal Tab")).toBeNull();
    expect(sessionPosts).toBe(0);
  });
});
