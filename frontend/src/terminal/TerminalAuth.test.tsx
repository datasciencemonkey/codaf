import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TerminalView, type UgTerminalStatus } from "./TerminalView";

vi.mock("../auth/webauthn", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../auth/webauthn")>();
  return { ...actual, mintTerminalWsTicket: vi.fn().mockResolvedValue("ticket-1") };
});

const SCOPES = ["model-serving", "ai-gateway", "genie", "files"];

const READY: UgTerminalStatus = {
  phase: "ready",
  installed: true,
  configured: true,
  model_location: "system.ai",
  default_claude_model: "system.ai.claude-opus-5-5",
  default_codex_model: "system.ai.gpt-5-5",
  bearer_ready: true,
  error: null,
  components: {
    ug: { ready: true },
    databricks_cli: { ready: true, version: "1.31.0" },
    claude: { ready: true },
    codex: { ready: true },
    configured: { ready: true },
    bearer: { ready: true },
  },
  auth: { mode: "OBO", cli_auth: "metadata-service", scopes: SCOPES, ready: true },
};

function stubWs(sent: string[]) {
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
}

describe("Terminal auth-mode indicator (#121)", () => {
  it("ready: compact OBO badge with the scope limits as secondary text and tooltip", () => {
    render(<TerminalView ugStatus={READY} />);
    const badge = screen.getByTestId("terminal-auth-mode");
    expect(badge.getAttribute("data-state")).toBe("ready");
    expect(screen.getByTestId("terminal-auth-mode-label").textContent).toBe("OBO");
    const scopes = screen.getByTestId("terminal-auth-scopes").textContent ?? "";
    for (const s of SCOPES) expect(scopes).toContain(s);
    const tip = badge.getAttribute("title") ?? "";
    expect(tip).toMatch(/as you/i);
    for (const s of SCOPES) expect(tip).toContain(s);
  });

  it("pending: the badge waits calmly for the owner session, no raw errors", () => {
    render(
      <TerminalView
        ugStatus={{
          ...READY,
          phase: "awaiting_bearer",
          configured: false,
          bearer_ready: false,
          auth: { ...READY.auth!, ready: false },
        }}
      />
    );
    const badge = screen.getByTestId("terminal-auth-mode");
    expect(badge.getAttribute("data-state")).toBe("pending");
    expect(badge.textContent).toMatch(/waiting for your session/i);
    expect(badge.textContent).not.toMatch(/error|503|failed/i);
    expect(screen.queryByRole("button", { name: /databricks current-user me/i })).toBeNull();
  });

  it("absent: an older backend without auth info renders no indicator and no chip", () => {
    render(<TerminalView ugStatus={{ ...READY, auth: null }} />);
    expect(screen.queryByTestId("terminal-auth-mode")).toBeNull();
    expect(screen.queryByRole("button", { name: /databricks current-user me/i })).toBeNull();
    // the coding-agent chips are unaffected
    expect(screen.getByRole("button", { name: /^Launch claude/i })).toBeTruthy();
  });

  it("the databricks chip types `databricks current-user me` into the PTY", async () => {
    const sent: string[] = [];
    stubWs(sent);
    try {
      render(
        <TerminalView
          liveWebSocket
          wsTicketRequired={false}
          initialTabs={[{ session_id: "term_obo1" }]}
          ugStatus={READY}
        />
      );
      await waitFor(() => {
        fireEvent.click(screen.getByRole("button", { name: /Run databricks current-user me/i }));
        expect(sent).toContain("databricks current-user me\n");
      });
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("the databricks chip stays available when only a coding agent failed to install", () => {
    render(
      <TerminalView
        ugStatus={{
          ...READY,
          phase: "error",
          error: "Couldn't install Codex.",
          components: { ...READY.components, codex: { ready: false } },
        }}
      />
    );
    expect(screen.getByRole("button", { name: /Run databricks current-user me/i })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Launch claude/i })).toBeNull();
  });

  it("broker origin: says it is the offline session and drops the OBO scope list", () => {
    render(
      <TerminalView
        ugStatus={{ ...READY, auth: { ...READY.auth!, origin: "broker", scopes: [] } }}
      />
    );
    const badge = screen.getByTestId("terminal-auth-mode");
    expect(badge.getAttribute("data-state")).toBe("ready");
    expect(badge.textContent).toMatch(/offline session/i);
    expect(screen.queryByTestId("terminal-auth-scopes")).toBeNull();
  });

  it("profile conflict: warns calmly that a CLI default profile overrides OBO", () => {
    render(
      <TerminalView ugStatus={{ ...READY, auth: { ...READY.auth!, conflict: "default_profile" } }} />
    );
    const badge = screen.getByTestId("terminal-auth-mode");
    expect(badge.getAttribute("data-state")).toBe("conflict");
    expect(badge.textContent).toMatch(/default profile/i);
    expect(badge.textContent).not.toMatch(/runs as you/i);
  });
});
