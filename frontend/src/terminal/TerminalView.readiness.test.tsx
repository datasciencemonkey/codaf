import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TerminalView, friendlyError, type UgTerminalStatus } from "./TerminalView";

// #126: one truthful readiness signal. #128: no dead buttons when the terminal is off.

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
  bearer_ready: true,
  error: null,
  components: {
    ug: { ready: true },
    databricks_cli: { ready: true },
    claude: { ready: true },
    codex: { ready: true },
    configured: { ready: true },
    bearer: { ready: true },
  },
  auth: { mode: "OBO", cli_auth: "metadata-service", scopes: SCOPES, ready: true, paused: false },
};

const pill = () => screen.getByTestId("terminal-ug-status-pill").textContent ?? "";
const authLine = () => screen.getByTestId("terminal-auth-mode");

describe("one truthful readiness signal (#126)", () => {
  it("never shows Ready beside 'Waiting for your session'", () => {
    render(
      <TerminalView
        ugStatus={{
          ...READY,
          phase: "awaiting_session",
          bearer_ready: false,
          auth: { ...READY.auth!, ready: false },
        }}
      />
    );
    expect(pill()).toBe("Waiting for your session");
    expect(pill()).not.toMatch(/ready/i);
    expect(authLine().textContent).toMatch(/waiting for your session/i);
    // Nothing to launch while no bearer is served
    expect(screen.queryByRole("button", { name: /^Launch claude/i })).toBeNull();
    expect(screen.queryByTestId("terminal-ug-components")).toBeNull();
  });

  it("paused plugin mode reads 'Paused · Sign in again' in both the pill and the auth line", () => {
    render(
      <TerminalView
        ugStatus={{
          ...READY,
          phase: "paused_auth",
          bearer_ready: false,
          auth: { ...READY.auth!, mode: "Unattended", ready: false, paused: true, scopes: [] },
        }}
      />
    );
    expect(pill()).toBe("Paused · Sign in again");
    expect(authLine().getAttribute("data-state")).toBe("paused");
    expect(authLine().textContent).toContain("Paused · Sign in again");
    expect(authLine().textContent).not.toMatch(/waiting/i);
    expect(screen.queryByRole("button", { name: /^Launch claude/i })).toBeNull();
  });

  it("paused before agents were ever set up still offers Set up (never a dead end)", () => {
    const onSetupUg = vi.fn();
    render(
      <TerminalView
        onSetupUg={onSetupUg}
        ugStatus={{
          phase: "paused_auth",
          installed: false,
          configured: false,
          components: { ug: { ready: false }, claude: { ready: false }, codex: { ready: false } },
          auth: { mode: "Unattended", ready: false, paused: true, scopes: [] },
        }}
      />
    );
    expect(pill()).toBe("Paused · Sign in again");
    screen.getByTestId("terminal-ug-setup-btn").click();
    expect(onSetupUg).toHaveBeenCalledTimes(1);
  });

  it("paused with every tool installed offers no Set up (sign in again is the action)", () => {
    render(
      <TerminalView
        onSetupUg={vi.fn()}
        ugStatus={{ ...READY, phase: "paused_auth", auth: { ...READY.auth!, ready: false, paused: true } }}
      />
    );
    expect(screen.queryByTestId("terminal-ug-setup-btn")).toBeNull();
  });

  it("paused with a stored setup error: pill reads Paused, the error and Retry stay visible", () => {
    const onSetupUg = vi.fn();
    render(
      <TerminalView
        onSetupUg={onSetupUg}
        ugStatus={{
          ...READY,
          phase: "paused_auth",
          error: "Couldn't install Codex. Retry; details are in the app logs.",
          auth: { ...READY.auth!, ready: false, paused: true },
        }}
      />
    );
    expect(pill()).toBe("Paused · Sign in again");
    expect(screen.getByTestId("terminal-ug-error").textContent).toContain("Couldn't install Codex");
    screen.getByTestId("terminal-ug-retry-btn").click();
    expect(onSetupUg).toHaveBeenCalledTimes(1);
  });

  it("Ready only with a served bearer: pill and auth line agree", () => {
    render(<TerminalView ugStatus={READY} />);
    expect(pill()).toBe("Ready · system.ai");
    expect(authLine().getAttribute("data-state")).toBe("ready");
  });

  it("renders each scope as its own unbreakable token (no 'ai-' / 'gateway' split)", () => {
    render(<TerminalView ugStatus={READY} />);
    const scopes = screen.getByTestId("terminal-auth-scopes");
    const tokens = within(scopes)
      .getAllByText(/./, { selector: ".codaf-ug-scope" })
      .map((el) => el.textContent);
    expect(tokens).toEqual(SCOPES);
  });
});

describe("disabled terminal (#128)", () => {
  const DISABLED: UgTerminalStatus = {
    phase: "disabled",
    enabled: false,
    installed: false,
    configured: false,
    auth: null,
  };

  it("shows one explanatory line instead of Set up and New Terminal Tab", () => {
    render(<TerminalView ugStatus={DISABLED} onSetupUg={vi.fn()} onCreateSession={vi.fn()} />);
    const note = screen.getByTestId("terminal-disabled");
    expect(note.textContent).toMatch(/Browser Terminal is off/i);
    expect(note.textContent).toMatch(/admin/i);
    expect(note.textContent).toContain("enable_terminal");
    expect(note.querySelector("code")?.textContent).toBe("enable_terminal");
    expect(screen.queryByRole("button", { name: /New Terminal Tab/i })).toBeNull();
    expect(screen.queryByTestId("terminal-ug-setup-btn")).toBeNull();
    expect(screen.queryByTestId("terminal-ug-bar")).toBeNull();
    expect(screen.queryByTestId("terminal-capacity-pill")).toBeNull();
    expect(screen.queryByText(/No active terminal sessions/i)).toBeNull();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });
});

describe("friendlyError (#128)", () => {
  it("never shows raw errno or traceback text, even from an older server", () => {
    expect(friendlyError("[Errno 2] No such file or directory: 'uv'")).toBe(
      "Coding agent setup failed. Retry; details are in the app logs."
    );
    expect(friendlyError("Traceback (most recent call last):\n  File ...")).not.toMatch(
      /Traceback/
    );
    expect(friendlyError("Couldn't install Codex.")).toBe("Couldn't install Codex.");
  });
});
