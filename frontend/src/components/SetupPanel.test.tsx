import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SetupPanel } from "./SetupPanel";

describe("SetupPanel truthful readiness & auth UX (C3/C4/C5)", () => {
  it("marks SSO OBO ready, hides failing Device-Code CTA when offline OAuth is off, and labels Omnigent Off", () => {
    render(
      <SetupPanel
        devMode={false}
        offlineOAuthEnabled={false}
        githubConfigured={false}
        setup={{
          min_databricks_cli: "1.31.0",
          databricks_auth_state: "INTERACTIVE_OBO_ONLY",
          github_authenticated: false,
          github_login: null,
          tools: {
            databricks: {
              binary: "databricks",
              required: true,
              min_version: "1.31.0",
              installed: true,
              path: "/usr/local/bin/databricks",
            },
            tmux: {
              binary: "tmux",
              required: false,
              min_version: "3.0",
              installed: false,
              path: null,
            },
          },
        }}
        omnigent={{
          enabled: false,
          running: false,
          paused_for_auth: false,
          server_url: null,
        }}
      />
    );

    // Databricks SSO + required tools both complete -> 2 / 4 (never stuck at 0/4!)
    expect(screen.getByTestId("setup-checklist").textContent).toContain("2 / 4 complete");
    expect(screen.queryByRole("button", { name: /Start Device-Code Login/i })).toBeNull();
    expect(screen.getByTestId("setup-databricks-card").textContent).toContain("Connected (SSO)");
    expect(screen.getByTestId("setup-github-card").textContent).toContain("Not configured");
    expect(screen.getByTestId("setup-omnigent-card").textContent).toContain("Off");
    expect(screen.getByTestId("setup-omnigent-card").textContent).not.toContain("Standby");
  });

  it("drops 'Optional' from the passkey heading when an admin enforces step-up (#97)", () => {
    const { rerender } = render(
      <SetupPanel devMode={false} requireWebAuthn passkeyCount={1} setup={null} omnigent={null} />
    );
    const card = () => screen.getByTestId("setup-passkey-card");
    expect(card().textContent).toContain("Passkey Protection (Touch ID Step-Up)");
    expect(card().textContent).not.toContain("Optional");

    rerender(
      <SetupPanel devMode={false} requireWebAuthn={false} setup={null} omnigent={null} />
    );
    expect(card().textContent).toContain("Passkey Protection (Optional Touch ID Step-Up)");
  });

  it("renders persistent GitHub Device Flow box with user code when flow is active (C4)", () => {
    render(
      <SetupPanel
        devMode={false}
        githubConfigured
        githubDeviceFlow={{
          flow_id: "fl_1",
          user_code: "WXYZ-1234",
          verification_uri: "https://github.com/login/device",
          interval: 5,
          polling: true,
        }}
        setup={null}
        omnigent={null}
      />
    );
    expect(screen.getByTestId("github-device-flow-box")).toBeTruthy();
    expect(screen.getByTestId("github-user-code").textContent).toBe("WXYZ-1234");
  });
});

describe("SetupPanel offline OAuth pointer", () => {
  it("names the DAB vars for overnight factory runs, not env-var jargon", () => {
    render(
      <SetupPanel
        devMode={false}
        setup={{
          min_databricks_cli: "1.31.0",
          databricks_auth_state: "INTERACTIVE_OBO_ONLY",
          github_authenticated: false,
          github_login: null,
          tools: {},
        }}
        omnigent={{ enabled: false, running: false, paused_for_auth: false, server_url: null }}
      />
    );
    const db = screen.getByTestId("setup-databricks-card").textContent ?? "";
    expect(db).not.toContain("CODAF_ENABLE_OFFLINE_OAUTH");
    expect(db).toContain("enable_offline_oauth=true");
    expect(db).toContain("oauth_client_id");
    expect(db).not.toContain("Unattended");
  });
});
