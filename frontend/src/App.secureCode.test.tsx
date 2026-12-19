import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// #138: the "Sign in with secure code" control is mounted in the top bar in live mode.

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("secure-code sign-in mount point (#138)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("shows the header button and starts the flow with the app's CSRF header", async () => {
    const posts: { url: string; headers: Record<string, string> }[] = [];
    const seen: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        seen.push(url);
        if (init?.method === "POST") {
          posts.push({ url, headers: init.headers as Record<string, string> });
        }
        if (url === "/api/me") return Promise.resolve(json({ csrf_token: "csrf-138", dev_mode: true }));
        if (url === "/api/auth/secure-code") {
          return Promise.resolve(json({ state: "signed_out", renews_until: null, scopes: [] }));
        }
        if (url === "/api/auth/secure-code/start") {
          return Promise.resolve(
            json({
              state: "code_shown",
              flow_id: "flow-138-abcdef",
              user_code: "WXYZ-1234",
              verification_uri: "https://ws.cloud.databricks.com/device/verification",
              expires_in: 600,
              tries_left: 3,
            })
          );
        }
        if (url === "/api/runs") return Promise.resolve(json({ runs: [] }));
        return Promise.resolve(json({}));
      })
    );
    const { container } = render(<App />);
    const btn = await screen.findByRole("button", { name: "Sign in with secure code" });
    expect(container.querySelector(".codaf-topbar-actions")?.contains(btn)).toBe(true);

    // Wait for /api/me so the CSRF token is known before the POST.
    await waitFor(() => expect(seen).toContain("/api/me"));
    await new Promise((r) => setTimeout(r, 20));
    fireEvent.click(btn);
    expect((await screen.findByTestId("secure-code-user-code")).textContent).toBe("WXYZ-1234");
    const start = posts.find((p) => p.url === "/api/auth/secure-code/start");
    expect(start?.headers["X-CoDAF-CSRF"]).toBe("csrf-138");
  });

  it("stays hidden when the status reply is not a secure-code status", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(json({})))
    );
    render(<App />);
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByTestId("secure-code-signin")).toBeNull();
  });
});
