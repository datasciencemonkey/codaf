import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const MCP_WRITE = {
  kind: "mcp_write_approval",
  id: "mcp_1",
  approval_id: "mcp_1",
  tool_name: "create_issue",
  args_sha256: "abc123def4567890",
  mcp_service: "main.tools.jira_mcp",
};

function stubBackend(attention: unknown[], routes: Record<string, Handler> = {}) {
  const calls: { method: string; url: string; body?: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ method, url, body: typeof init?.body === "string" ? init.body : undefined });
      const custom = routes[`${method} ${url}`];
      if (custom) return Promise.resolve().then(() => custom(init));
      if (url === "/api/me") return Promise.resolve(json({ csrf_token: "csrf", dev_mode: true }));
      if (url === "/api/auth/status") return Promise.resolve(json({ auth_state: "RUNNING" }));
      if (url === "/api/attention") return Promise.resolve(json({ items: attention }));
      return Promise.resolve(json({}));
    })
  );
  return calls;
}

async function renderLive() {
  window.history.replaceState(null, "", "#attention");
  render(<App />);
  await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));
}

const posts = (calls: { method: string; url: string; body?: string }[], suffix: string) =>
  calls.filter((c) => c.method === "POST" && c.url.endsWith(suffix));

describe("Approvals for the main agent's requests (#184)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("approves an MCP write for the exact service shown on its card", async () => {
    const calls = stubBackend([MCP_WRITE], {
      "POST /api/mcp-approvals/mcp_1/approve": () => json({ status: "executed" }),
    });
    await renderLive();
    fireEvent.click(await screen.findByRole("button", { name: "Approve & Execute" }));
    await waitFor(() => expect(posts(calls, "/approve")).toHaveLength(1));
    expect(JSON.parse(posts(calls, "/approve")[0].body!)).toEqual({
      expected_args_sha256: "abc123def4567890",
      expected_mcp_service: "main.tools.jira_mcp",
    });
  });
});
