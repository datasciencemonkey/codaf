import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TerminalView } from "./TerminalView";

vi.mock("../auth/webauthn", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../auth/webauthn")>();
  return {
    ...actual,
    mintTerminalWsTicket: vi.fn().mockResolvedValue("ticket-1"),
  };
});

describe("TerminalView", () => {
  it("renders SSH deep-link command, opens tabs up to capacity, and closes optimistically (A2/A3)", () => {
    render(
      <TerminalView
        maxSessions={2}
        initialTabs={[{ session_id: "term_1", ssh_command: "databricks sandbox ssh codaf-run1" }]}
      />
    );
    expect(screen.getByText(/databricks sandbox ssh codaf-run1/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /New Terminal Tab/i }));
    expect(screen.getByRole("tab", { name: "term_2" })).toBeTruthy();
    // At capacity = 2 -> button disabled with capacity hint
    const capBtn = screen.getByRole("button", { name: /Max 2 terminals/i }) as HTMLButtonElement;
    expect(capBtn.disabled).toBe(true);

    // The selected tab's chip carries is-selected (the accent-tint look that reads in dark mode)
    const chipOf = (name: string) => screen.getByRole("tab", { name }).closest(".codaf-tab-chip")!;
    expect(chipOf("term_2").classList.contains("is-selected")).toBe(true);
    expect(chipOf("term_1").classList.contains("is-selected")).toBe(false);
    fireEvent.click(screen.getByRole("tab", { name: "term_1" }));
    expect(chipOf("term_1").classList.contains("is-selected")).toBe(true);
    expect(chipOf("term_2").classList.contains("is-selected")).toBe(false);

    // Closing removes tab chip immediately
    fireEvent.click(screen.getByRole("button", { name: "Close term_2" }));
    expect(screen.queryByRole("tab", { name: "term_2" })).toBeNull();
  });

  it("never mints a WebAuthn WS ticket when wsTicketRequired is false (C1)", async () => {
    const { mintTerminalWsTicket } = await import("../auth/webauthn");
    vi.mocked(mintTerminalWsTicket).mockClear();

    const openedUrls: string[] = [];
    class FakeWS {
      static OPEN = 1;
      readyState = 1;
      onopen: (() => void) | null = null;
      onmessage: ((e: { data: string }) => void) | null = null;
      onclose: ((e: { code: number }) => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(url: string) {
        openedUrls.push(url);
      }
      send() {}
      close() {}
    }
    vi.stubGlobal("WebSocket", FakeWS);
    try {
      render(
        <TerminalView
          liveWebSocket
          devMode={false}
          wsTicketRequired={false}
          csrfToken="csrf-tok"
          initialTabs={[{ session_id: "term_abcdef1234" }]}
        />
      );
      await waitFor(() => expect(openedUrls.length).toBe(1));
      expect(mintTerminalWsTicket).not.toHaveBeenCalled();
      expect(openedUrls[0]).not.toContain("ws_ticket");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("ready bar shows Ready + quick-launch chips that type plain claude / codex / ug status", async () => {
    const onSetupUg = vi.fn();
    const sent: string[] = [];
    class FakeWS {
      static OPEN = 1;
      readyState = 1;
      onopen: (() => void) | null = null;
      onmessage: ((e: { data: string }) => void) | null = null;
      onclose: ((e: { code: number }) => void) | null = null;
      onerror: (() => void) | null = null;
      send(msg: string) {
        sent.push(msg);
      }
      close() {}
    }
    vi.stubGlobal("WebSocket", FakeWS);
    try {
      render(
        <TerminalView
          liveWebSocket
          wsTicketRequired={false}
          csrfToken="csrf-tok"
          initialTabs={[{ session_id: "term_ug1" }]}
          ugStatus={{ ...READY }}
          onSetupUg={onSetupUg}
        />
      );
      expect(screen.getByTestId("terminal-ug-bar").getAttribute("data-phase")).toBe("ready");
      expect(screen.getByTestId("terminal-ug-status-pill").textContent).toContain("Ready");
      // Happy path: no manual Re-wire / Retry button, no error text
      expect(screen.queryByTestId("terminal-ug-setup-btn")).toBeNull();
      expect(screen.queryByTestId("terminal-ug-retry-btn")).toBeNull();
      expect(screen.queryByTestId("terminal-ug-error")).toBeNull();

      await waitFor(() => {
        fireEvent.click(screen.getByRole("button", { name: /^Launch claude/i }));
        expect(sent).toContain("claude\n");
      });
      fireEvent.click(screen.getByRole("button", { name: /^Launch codex/i }));
      expect(sent).toContain("codex\n");
      fireEvent.click(screen.getByRole("button", { name: /^ug status$/i }));
      expect(sent).toContain("ug status\n");
      expect(onSetupUg).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("provisioning bar shows progress + per-component readiness and no launch chips", () => {
    render(
      <TerminalView
        ugStatus={{
          ...READY,
          phase: "provisioning",
          step: "Installing Codex",
          installing: true,
          configured: false,
          components: {
            ...READY.components!,
            codex: { ready: false },
            configured: { ready: false },
          },
        }}
        onSetupUg={vi.fn()}
      />
    );
    expect(screen.getByTestId("terminal-ug-status-pill").textContent).toContain(
      "Setting up coding agents"
    );
    expect(screen.getByTestId("terminal-ug-step").textContent).toContain("Installing Codex");
    const comps = screen.getByTestId("terminal-ug-components");
    expect(comps.querySelector('[data-component="claude"]')?.className).toContain("is-done");
    expect(comps.querySelector('[data-component="codex"]')?.className).toContain("is-pending");
    expect(screen.queryByRole("button", { name: /^Launch claude/i })).toBeNull();
    expect(screen.queryByTestId("terminal-ug-retry-btn")).toBeNull();
  });

  it("awaiting-bearer reads as connecting, with a Connect now way out (never stuck)", () => {
    const onSetupUg = vi.fn();
    render(
      <TerminalView
        ugStatus={{ ...READY, phase: "awaiting_bearer", configured: false }}
        onSetupUg={onSetupUg}
        touchIdSuffix=" (Touch ID)"
      />
    );
    expect(screen.getByTestId("terminal-ug-status-pill").textContent).toContain(
      "Setting up coding agents"
    );
    expect(screen.getByTestId("terminal-ug-step").textContent).toMatch(/Connecting/i);
    const connect = screen.getByTestId("terminal-ug-connect-btn");
    expect(connect.textContent).toContain("Connect now");
    fireEvent.click(connect);
    expect(onSetupUg).toHaveBeenCalledTimes(1);
  });

  it("error bar shows one short friendly line + Retry, never a raw stderr wall", () => {
    const onSetupUg = vi.fn();
    const wall = "sh: 1: sudo: not found\ncurl: (23) Failed writing body\n" + "x".repeat(600);
    render(
      <TerminalView
        ugStatus={{ ...READY, phase: "error", configured: false, error: wall, last_error: wall }}
        onSetupUg={onSetupUg}
        touchIdSuffix=" (Touch ID)"
      />
    );
    const err = screen.getByTestId("terminal-ug-error");
    expect(err.textContent).not.toContain("\n");
    expect((err.textContent ?? "").length).toBeLessThanOrEqual(200);
    expect(err.textContent).toContain("sudo: not found");
    const retry = screen.getByTestId("terminal-ug-retry-btn");
    expect(retry.textContent).toContain("Retry");
    fireEvent.click(retry);
    expect(onSetupUg).toHaveBeenCalledTimes(1);
  });

  it("idle (auto-provision off) offers a single Set up button", () => {
    const onSetupUg = vi.fn();
    render(
      <TerminalView
        ugStatus={{
          installed: false,
          configured: false,
          phase: "idle",
          auto_provision: false,
        }}
        onSetupUg={onSetupUg}
      />
    );
    fireEvent.click(screen.getByTestId("terminal-ug-setup-btn"));
    expect(onSetupUg).toHaveBeenCalledTimes(1);
  });
});

const READY = {
  phase: "ready" as const,
  installed: true,
  ug_version: "0.2.5",
  configured: true,
  model_location: "system.ai",
  default_claude_model: "system.ai.claude-opus-5-5",
  default_codex_model: "system.ai.gpt-5-5",
  bearer_ready: true,
  error: null,
  components: {
    ug: { ready: true, version: "0.2.5" },
    databricks_cli: { ready: true, version: "1.31.0" },
    claude: { ready: true },
    codex: { ready: true },
    configured: { ready: true },
    bearer: { ready: true },
  },
};
