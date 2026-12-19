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

const PROPOSAL = {
  kind: "proposed_run",
  id: "proposal:12",
  intake_id: 12,
  factory_id: "codaf-live",
  tickets: [
    {
      issue_number: 7,
      title: "Add a health route",
      body_hash: "h7",
      paths: ["backend/"],
      depends_on: [],
      est_usd: 1.5,
      approved: true,
    },
    {
      issue_number: 8,
      title: "Ship it",
      body_hash: "h8",
      paths: ["frontend/"],
      depends_on: [7],
      est_usd: 2,
      approved: false,
    },
  ],
  unknown_issues: [],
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

  it("approves a proposal with every ticket's reviewed hash, paths and dependencies", async () => {
    const calls = stubBackend([PROPOSAL], {
      "POST /api/proposals/12/approve": () =>
        json({
          intake_id: 12,
          state: "approved",
          tickets: [
            { issue_number: 7, launch_status: "queued_for_gate", run_id: "run_a" },
            { issue_number: 8, launch_status: "queued_for_gate", run_id: "run_b" },
          ],
        }),
    });
    await renderLive();
    fireEvent.click(await screen.findByRole("button", { name: "Approve & Launch" }));
    await waitFor(() => expect(posts(calls, "/api/proposals/12/approve")).toHaveLength(1));
    expect(JSON.parse(posts(calls, "/api/proposals/12/approve")[0].body!)).toEqual({
      tickets: [
        {
          issue_number: 7,
          expected_body_hash: "h7",
          expected_paths: ["backend/"],
          expected_depends_on: [],
        },
        {
          issue_number: 8,
          expected_body_hash: "h8",
          expected_paths: ["frontend/"],
          expected_depends_on: [7],
        },
      ],
    });
    await waitFor(() =>
      expect(screen.getByTestId("action-banner").textContent).toBe(
        "Approved proposal: 2 runs queued for the 6-check Gate"
      )
    );
  });

  it("dismisses a proposal", async () => {
    const calls = stubBackend([PROPOSAL], {
      "POST /api/proposals/12/dismiss": () => json({ intake_id: 12, state: "rejected" }),
    });
    await renderLive();
    fireEvent.click(await screen.findByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(posts(calls, "/api/proposals/12/dismiss")).toHaveLength(1));
  });
});

const BLOCKED_COMMAND = "databricks jobs delete 123";

describe("Approving a blocked call (#191)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("sends the sha256 the browser computed over the exact text it displayed", async () => {
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(BLOCKED_COMMAND));
    const hex = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
    const calls = stubBackend(
      [
        {
          kind: "awaiting_input",
          id: "run_a",
          run_id: "run_a",
          factory_id: "f-191",
          issue_number: 7,
          approvals: [
            {
              request_id: 5,
              tool: "Bash",
              command: BLOCKED_COMMAND,
              command_sha256: hex,
              reason: "Destructive action blocked",
              approvable: true,
              not_approvable_reason: null,
              status: "pending",
              decision_note: null,
            },
          ],
          sign_in_required: false,
        },
      ],
      { "POST /api/runs/run_a/approvals/5/approve": () => json({ status: "approved" }) }
    );
    await renderLive();
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    await waitFor(() => expect(posts(calls, "/approvals/5/approve")).toHaveLength(1));
    expect(JSON.parse(posts(calls, "/approvals/5/approve")[0].body!)).toEqual({
      expected_command_sha256: hex,
    });
  });
});
