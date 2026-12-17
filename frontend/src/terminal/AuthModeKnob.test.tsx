import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TerminalView, type AuthModeOption, type UgTerminalStatus } from "./TerminalView";

vi.mock("../auth/webauthn", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../auth/webauthn")>();
  return { ...actual, mintTerminalWsTicket: vi.fn().mockResolvedValue("ticket-1") };
});

const NOW = 1_800_000_000;
const SCOPES = ["model-serving", "ai-gateway", "genie", "files"];

const OWL_OFF: AuthModeOption = {
  id: "night-owl",
  label: "Night Owl",
  state: "off",
  badge: "Off · agents use your browser session",
  detail: null,
  error: null,
  scopes: SCOPES,
  can_forget: false,
};

function status(owl: Partial<AuthModeOption>, selected = "obo"): UgTerminalStatus {
  return {
    phase: "ready",
    installed: true,
    configured: true,
    bearer_ready: true,
    components: { databricks_cli: { ready: true } },
    auth: {
      mode: selected === "obo" ? "OBO" : "Night Owl",
      cli_auth: "metadata-service",
      scopes: SCOPES,
      ready: true,
      origin: selected === "obo" ? "obo" : "broker",
      knob: {
        selected,
        options: [{ id: "obo", label: "OBO" }, { ...OWL_OFF, ...owl }],
      },
    },
  };
}

describe("Terminal auth-mode knob (#122)", () => {
  it("absent: no plugin mode means no knob at all (Marketplace)", () => {
    const st = status({});
    st.auth!.knob = null;
    render(<TerminalView ugStatus={st} />);
    expect(screen.queryByTestId("terminal-auth-knob")).toBeNull();
    expect(screen.getByTestId("terminal-auth-mode")).toBeTruthy();
  });

  it("off: OBO is pressed, labels and badge come from the server, toggling calls back", () => {
    const onSelect = vi.fn();
    render(<TerminalView ugStatus={status({})} onSelectAuthMode={onSelect} />);
    const knob = screen.getByTestId("terminal-auth-knob");
    expect(knob.getAttribute("data-state")).toBe("off");
    const obo = screen.getByRole("radio", { name: "OBO" });
    const owl = screen.getByRole("radio", { name: "Night Owl" });
    expect(obo.getAttribute("aria-checked")).toBe("true");
    expect(owl.getAttribute("aria-checked")).toBe("false");
    expect(screen.getByTestId("terminal-auth-knob-badge").textContent).toBe(OWL_OFF.badge);
    fireEvent.click(owl);
    expect(onSelect).toHaveBeenCalledWith("night-owl", "Night Owl");
    expect(screen.queryByTestId("terminal-auth-knob-forget")).toBeNull();
  });

  it("enabling: shows the user code and a safe verification link, never a device code", () => {
    render(
      <TerminalView
        ugStatus={status({
          state: "enabling",
          badge: "Waiting for your Databricks sign-in",
          flow_id: "opaque-flow",
          user_code: "OWL-0001",
          verification_uri: "https://ws.cloud.databricks.com/oidc/device",
          code_expires_at: NOW + 600,
        })}
        nowSeconds={NOW}
      />
    );
    const code = screen.getByTestId("terminal-auth-knob-code");
    expect(code.textContent).toContain("OWL-0001");
    expect(code.textContent).toMatch(/10 min/);
    const link = screen.getByRole("link", { name: /ws\.cloud\.databricks\.com/ });
    expect(link.getAttribute("href")).toBe("https://ws.cloud.databricks.com/oidc/device");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(screen.getByRole("radio", { name: "Night Owl" }).getAttribute("aria-checked")).toBe(
      "true"
    );
    expect(document.body.textContent).not.toMatch(/device_code|opaque-flow/);
  });

  it("enabling: a userinfo-trick link is shown as text, not a link", () => {
    render(
      <TerminalView
        ugStatus={status({
          state: "enabling",
          user_code: "OWL-0003",
          verification_uri: "https://ws.cloud.databricks.com@evil.example/oidc/device",
        })}
      />
    );
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("enabling: a non-http(s) verification link is shown as text, not a link", () => {
    render(
      <TerminalView
        ugStatus={status({
          state: "enabling",
          user_code: "OWL-0002",
          verification_uri: "javascript:alert(1)",
        })}
      />
    );
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("active: freshness, last refresh and next refresh, plus a passkey-guarded Forget", () => {
    const onForget = vi.fn();
    render(
      <TerminalView
        ugStatus={status(
          {
            state: "active",
            badge: "On · agents keep running while you're away",
            can_forget: true,
            token_expires_at: NOW + 52 * 60,
            last_refresh_at: NOW - 3 * 60,
            next_refresh_at: NOW + 32 * 60,
            session_expires_at: NOW + 20 * 3600,
          },
          "night-owl"
        )}
        nowSeconds={NOW}
        touchIdSuffix=" (Touch ID)"
        onForgetAuthMode={onForget}
      />
    );
    const fresh = screen.getByTestId("terminal-auth-knob-freshness").textContent ?? "";
    expect(fresh).toMatch(/fresh for 52 min/);
    expect(fresh).toMatch(/refreshed 3 min ago/);
    expect(fresh).toMatch(/next in 32 min/);
    expect(fresh).toMatch(/sign-in lasts 20 h/);
    expect(screen.getByTestId("terminal-auth-mode-label").textContent).toBe("Night Owl");
    const forget = screen.getByTestId("terminal-auth-knob-forget");
    expect(forget.textContent).toBe("Forget credential (Touch ID)");
    fireEvent.click(forget);
    expect(onForget).toHaveBeenCalledWith("night-owl", "Night Owl");
  });

  it("paused: asks for a re-login instead of falling back silently", () => {
    const onSelect = vi.fn();
    render(
      <TerminalView
        ugStatus={status(
          {
            state: "paused_auth",
            badge: "Paused · Databricks needs you to sign in again",
            error: "Databricks ended the session. Sign in again to keep agents going.",
            can_forget: true,
          },
          "night-owl"
        )}
        onSelectAuthMode={onSelect}
      />
    );
    expect(screen.getByTestId("terminal-auth-knob").getAttribute("data-state")).toBe(
      "paused_auth"
    );
    expect(screen.getByTestId("terminal-auth-knob-error").textContent).toMatch(/Sign in again/);
    fireEvent.click(screen.getByTestId("terminal-auth-knob-relogin"));
    expect(onSelect).toHaveBeenCalledWith("night-owl", "Night Owl");
  });

  it("unavailable: the option is disabled and the server hint is shown", () => {
    render(
      <TerminalView
        ugStatus={status({
          state: "unavailable",
          badge: "Not configured on this app",
          detail: "Set CODAF_ENABLE_OFFLINE_OAUTH=true and CODAF_OAUTH_CLIENT_ID.",
        })}
      />
    );
    expect((screen.getByRole("radio", { name: "Night Owl" }) as HTMLButtonElement).disabled).toBe(
      true
    );
    expect(screen.getByTestId("terminal-auth-knob").textContent).toMatch(/CODAF_ENABLE_OFFLINE/);
  });

  it("error line: a client-side failure shows one short line, never a stack trace", () => {
    render(
      <TerminalView
        ugStatus={status({})}
        authModeError={"Couldn't start the sign-in.\nTraceback (most recent call last):\n  x"}
      />
    );
    const err = screen.getByTestId("terminal-auth-knob-error");
    expect(err.textContent).toBe("Couldn't start the sign-in.");
  });

  it("busy: both options are disabled while a switch is in flight", () => {
    render(<TerminalView ugStatus={status({})} authModeBusy />);
    for (const r of screen.getAllByRole("radio")) {
      expect((r as HTMLButtonElement).disabled).toBe(true);
    }
  });
});
