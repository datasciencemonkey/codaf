import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { buildWebAuthnHeader } from "./auth/webauthn";

// Only the step-up assertion is stubbed; dev-mode tests never reach it.
vi.mock("./auth/webauthn", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./auth/webauthn")>();
  return { ...actual, buildWebAuthnHeader: vi.fn(() => new Promise<string>(() => {})) };
});

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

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
  issue_url: "https://github.com/datasciencemonkey/codaf/issues/95",
};

const NEEDS_HUMAN = {
  kind: "needs_human",
  id: "run-h",
  run_id: "run-h",
  factory_id: "codaf-demo",
  issue_number: 3,
  summary: "Gate failed",
};

const FACTORY = {
  factory_id: "codaf-demo",
  name: "CoDAF Demo Factory",
  config_version: 1,
  config: { intent: "Ship PRs", repo: "datasciencemonkey/codaf", execution_target: "in_app" },
};

interface Setup {
  me?: Record<string, unknown>;
  github?: Record<string, unknown>;
  attention?: unknown[];
  runs?: () => unknown[];
  routes?: Record<string, Handler>;
}

function stubBackend({ me, github, attention = [TICKET], runs = () => [], routes = {} }: Setup) {
  const calls: { method: string; url: string; body?: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ method, url, body: typeof init?.body === "string" ? init.body : undefined });
      const custom = routes[`${method} ${url}`];
      if (custom) return Promise.resolve().then(() => custom(init));
      if (url === "/api/me") {
        return Promise.resolve(json({ csrf_token: "csrf", dev_mode: true, ...me }));
      }
      if (url === "/api/auth/status") return Promise.resolve(json({ auth_state: "RUNNING" }));
      if (url === "/api/github/auth/status") {
        return Promise.resolve(
          json({ authenticated: true, login: "octocat", configured: true, ...github })
        );
      }
      if (url === "/api/attention") return Promise.resolve(json({ items: attention }));
      if (url === "/api/factories") return Promise.resolve(json({ factories: [FACTORY] }));
      if (url === "/api/runs") return Promise.resolve(json({ runs: runs() }));
      return Promise.resolve(json({}));
    })
  );
  return calls;
}

async function renderLive() {
  render(<App />);
  await waitFor(() => expect(screen.getByTestId("status-bar").textContent).toContain("RUNNING"));
}

const banner = () => screen.getByTestId("action-banner").textContent ?? "";

describe("Browser delivery loop & informed approvals (#95/#97)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(buildWebAuthnHeader).mockClear();
    window.localStorage.clear();
    window.history.replaceState(null, "", "#attention");
  });

  it("Approve & Launch queues a run, reports it, and shows it on Factories & Runs", async () => {
    let launched = false;
    const calls = stubBackend({
      runs: () =>
        launched
          ? [
              {
                run_id: "run_abc123",
                factory_id: "codaf-demo",
                issue_number: 95,
                attempt: 1,
                target: "in_app",
                state: "queued",
              },
            ]
          : [],
      routes: {
        "POST /api/tickets/codaf-demo/95/approve": () => {
          launched = true;
          return json({
            factory_id: "codaf-demo",
            issue_number: 95,
            approved_body_hash: "hash-95",
            launch_status: "queued_for_gate",
            run_id: "run_abc123",
            run_state: "queued",
            already_active: false,
          });
        },
      },
    });
    await renderLive();
    expect(
      screen.getByRole("link", { name: "View issue #95 on GitHub ↗" }).getAttribute("href")
    ).toBe("https://github.com/datasciencemonkey/codaf/issues/95");

    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));
    await waitFor(() =>
      expect(banner()).toBe("Approved #95 — run run_abc123 queued for the 6-check Gate")
    );
    const approve = calls.find((c) => c.method === "POST" && c.url.endsWith("/approve"));
    expect(JSON.parse(approve!.body!)).toEqual({
      expected_body_hash: "hash-95",
      expected_paths: ["backend/**"],
      expected_depends_on: [],
    });

    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    await waitFor(() => expect(screen.getByTestId("run-run_abc123").textContent).toContain("queued"));
  });

  it("reports the existing active run instead of claiming a new launch", async () => {
    stubBackend({
      routes: {
        "POST /api/tickets/codaf-demo/95/approve": () =>
          json({ run_id: "run_live", run_state: "running", already_active: true }),
      },
    });
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));
    await waitFor(() =>
      expect(banner()).toBe("Approved #95 — run run_live is already running (no duplicate launched)")
    );
  });

  it("explains a 409 TOCTOU mismatch and refreshes the queue", async () => {
    const calls = stubBackend({
      routes: {
        "POST /api/tickets/codaf-demo/95/approve": () =>
          json({ detail: "Ticket changed since review (expected_body_hash...)" }, 409),
      },
    });
    await renderLive();
    const before = calls.filter((c) => c.url === "/api/attention").length;
    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch" }));
    await waitFor(() =>
      expect(banner()).toBe("Ticket changed since review — refresh and re-inspect before approving")
    );
    expect(screen.getByTestId("action-banner").className).toContain("is-err");
    await waitFor(() =>
      expect(calls.filter((c) => c.url === "/api/attention").length).toBeGreaterThan(before)
    );
  });

  it("syncs GitHub issues from a factory card and refreshes the Attention Queue", async () => {
    const calls = stubBackend({
      routes: {
        "POST /api/github/factories/codaf-demo/sync": () =>
          json({
            factory_id: "codaf-demo",
            repo: "datasciencemonkey/codaf",
            synced: 3,
            needs_approval: 2,
            tickets: [],
          }),
      },
    });
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    const before = calls.filter((c) => c.url === "/api/attention").length;
    fireEvent.click(screen.getByRole("button", { name: "Sync GitHub Issues" }));
    await waitFor(() =>
      expect(banner()).toBe("Synced 3 open issues from datasciencemonkey/codaf — 2 need approval")
    );
    await waitFor(() =>
      expect(calls.filter((c) => c.url === "/api/attention").length).toBeGreaterThan(before)
    );
  });

  it("uses singular wording for one synced issue", async () => {
    stubBackend({
      routes: {
        "POST /api/github/factories/codaf-demo/sync": () =>
          json({ repo: "datasciencemonkey/codaf", synced: 1, needs_approval: 1, tickets: [] }),
      },
    });
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    fireEvent.click(screen.getByRole("button", { name: "Sync GitHub Issues" }));
    await waitFor(() =>
      expect(banner()).toBe("Synced 1 open issue from datasciencemonkey/codaf — 1 needs approval")
    );
  });

  it("disables Sync GitHub Issues with a reason and a Settings link when signed out", async () => {
    stubBackend({ github: { authenticated: false, login: null } });
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    const sync = screen.getByRole("button", { name: "Sync GitHub Issues" }) as HTMLButtonElement;
    expect(sync.disabled).toBe(true);
    expect(sync.getAttribute("title")).toBe("Connect GitHub in Settings to sync issues");
    const card = screen.getByTestId("factory-codaf-demo");
    expect(card.textContent).toContain("Connect GitHub in Settings to sync issues");
    fireEvent.click(screen.getByRole("button", { name: "Open Settings" }));
    expect(screen.getByTestId("setup-github-card")).toBeTruthy();
  });

  it("explains an unconfigured GitHub app on the disabled Sync button", async () => {
    stubBackend({ github: { authenticated: false, login: null, configured: false } });
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    const sync = screen.getByRole("button", { name: "Sync GitHub Issues" }) as HTMLButtonElement;
    expect(sync.disabled).toBe(true);
    expect(sync.getAttribute("title")).toBe(
      "GitHub sign-in is not configured yet — see Settings to set it up"
    );
  });

  it("surfaces a network failure on a privileged run action as an error banner", async () => {
    stubBackend({
      attention: [NEEDS_HUMAN],
      routes: {
        "POST /api/runs/run-h/retry": () => {
          throw new TypeError("Network down");
        },
      },
    });
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: "Retry Run" }));
    await waitFor(() => expect(banner()).toBe("Network down"));
    expect(screen.getByTestId("action-banner").className).toContain("is-err");
  });

  it("names the exact action in the Touch ID sheet and badges enforced buttons", async () => {
    stubBackend({ me: { dev_mode: false, webauthn_active: true } });
    await renderLive();
    fireEvent.click(screen.getByRole("button", { name: "Approve & Launch (Touch ID)" }));
    await waitFor(() =>
      expect(screen.getByTestId("stepup-action-label").textContent).toBe(
        "Approve & launch ticket codaf-demo #95 ($4.50, 1 path)"
      )
    );
    expect(vi.mocked(buildWebAuthnHeader)).toHaveBeenCalledWith(
      expect.objectContaining({ method: "POST", pathWithQuery: "/api/tickets/codaf-demo/95/approve" })
    );

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Dismiss passkey prompt" }));
    });
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    fireEvent.click(screen.getByRole("button", { name: "Sync GitHub Issues (Touch ID)" }));
    await waitFor(() =>
      expect(screen.getByTestId("stepup-action-label").textContent).toBe(
        "Sync GitHub issues for codaf-demo (datasciencemonkey/codaf)"
      )
    );
    // With a factory registered, the form sits behind its disclosure (#108)
    fireEvent.click(screen.getByRole("button", { name: "+ Register a factory" }));
    expect(screen.getByRole("button", { name: "Create Factory (Touch ID)" })).toBeTruthy();
  });

  it("keeps buttons free of Touch ID badges in dev bypass even if a passkey is active", async () => {
    stubBackend({ me: { dev_mode: true, webauthn_active: true } });
    await renderLive();
    expect(screen.getByRole("button", { name: "Approve & Launch" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Factories & Runs/ }));
    fireEvent.click(screen.getByRole("button", { name: "+ Register a factory" }));
    expect(screen.getByRole("button", { name: "Create Factory" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sync GitHub Issues" })).toBeTruthy();
  });
});
