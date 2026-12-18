import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Issue #122: the terminal bar's OBO <-> plugin-mode knob talks to the neutral core routes.

interface FakeResponse {
  ok: boolean;
  status: number;
  json: () => Promise<unknown>;
}

const respond = (body: unknown, status = 200): Promise<FakeResponse> =>
  Promise.resolve({ ok: status >= 200 && status < 300, status, json: async () => body });

const withKnob = (owl: Record<string, unknown>, selected = "obo") => ({
  phase: "ready",
  installed: true,
  configured: true,
  installing: false,
  components: { databricks_cli: { ready: true } },
  auth: {
    mode: selected === "obo" ? "OBO" : "Night Owl",
    cli_auth: "metadata-service",
    scopes: [],
    ready: true,
    origin: "obo",
    knob: {
      selected,
      options: [
        { id: "obo", label: "OBO" },
        { id: "night-owl", label: "Night Owl", state: "off", badge: "Off", ...owl },
      ],
    },
  },
});

let ugStatus: Record<string, unknown>;
let statusCalls: number;
let posts: { url: string; body: string }[];
let postReply: { body: unknown; status: number };

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("terminal auth-mode knob wiring (#122)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    window.location.hash = "#/terminal";
    statusCalls = 0;
    posts = [];
    ugStatus = withKnob({});
    postReply = { body: withKnob({ state: "enabling", user_code: "OWL-1" }), status: 200 };
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/me") return respond({ csrf_token: "csrf", dev_mode: true });
        if (url === "/api/terminal/ug/status") {
          statusCalls += 1;
          return respond(ugStatus);
        }
        if (url === "/api/terminal/sessions") return respond({ sessions: [], max_sessions: 2 });
        if (url.startsWith("/api/terminal/auth-mode") && init?.method === "POST") {
          posts.push({ url, body: String(init.body) });
          return respond(postReply.body, postReply.status);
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

  it("turning the knob on posts the mode id and polls quickly while signing in", async () => {
    render(<App />);
    await advance(50);
    fireEvent.click(screen.getByRole("radio", { name: "Night Owl" }));
    await advance(10);
    expect(posts).toEqual([{ url: "/api/terminal/auth-mode", body: '{"mode":"night-owl"}' }]);
    expect(screen.getByTestId("terminal-auth-knob-code").textContent).toContain("OWL-1");

    ugStatus = withKnob({ state: "enabling", user_code: "OWL-1" });
    const before = statusCalls;
    await advance(3_100);
    expect(statusCalls).toBe(before + 1);

    ugStatus = withKnob({ state: "active", can_forget: true }, "night-owl");
    await advance(3_100);
    expect(screen.getByTestId("terminal-auth-knob").getAttribute("data-state")).toBe("active");
  });

  it("OFF posts obo and Forget posts to the forget route", async () => {
    ugStatus = withKnob({ state: "active", can_forget: true }, "night-owl");
    postReply = { body: withKnob({ state: "off", can_forget: true }), status: 200 };
    render(<App />);
    await advance(50);
    fireEvent.click(screen.getByRole("radio", { name: "OBO" }));
    await advance(10);
    fireEvent.click(screen.getByTestId("terminal-auth-knob-forget"));
    await advance(10);
    expect(posts).toEqual([
      { url: "/api/terminal/auth-mode", body: '{"mode":"obo"}' },
      { url: "/api/terminal/auth-mode/forget", body: '{"mode":"night-owl"}' },
    ]);
  });

  it("a refused switch shows the server's one-line reason in the knob", async () => {
    postReply = { body: { detail: "Night Owl isn't configured on this app." }, status: 409 };
    render(<App />);
    await advance(50);
    fireEvent.click(screen.getByRole("radio", { name: "Night Owl" }));
    await advance(10);
    expect(screen.getByTestId("terminal-auth-knob-error").textContent).toBe(
      "Night Owl isn't configured on this app."
    );
  });
});
