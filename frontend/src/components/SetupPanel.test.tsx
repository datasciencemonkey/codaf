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

describe("SetupPanel unattended terminal auth prerequisites (#127)", () => {
  const base = {
    min_databricks_cli: "1.31.0",
    databricks_auth_state: "INTERACTIVE_OBO_ONLY",
    github_authenticated: false,
    github_login: null,
    tools: {},
  };
  const omnigent = { enabled: false, running: false, paused_for_auth: false, server_url: null };
  const card = () => screen.getByTestId("setup-unattended-auth-card");
  const row = (name: string) => screen.getByTestId(`unattended-prereq-${name}`);

  it("lists every prerequisite: DAB vars, support-enabled device-code app, scopes, 24 h cap", () => {
    render(<SetupPanel devMode={false} setup={base} omnigent={omnigent} />);
    const text = card().textContent ?? "";
    for (const needed of [
      "build_variant=dev",
      "auth_plugin_paths=",
      "enable_offline_oauth=true",
      "oauth_client_id=CLIENT_ID",
      "custom OAuth app",
      "device code",
      "Databricks support",
      "24\u00a0h",
    ]) {
      expect(text).toContain(needed);
    }
    // Scopes as separate unbreakable chips that copy as the exact space-separated list.
    const scopes = Array.from(card().querySelectorAll("[data-testid=unattended-scopes] code")).map(
      (c) => c.textContent
    );
    expect(scopes.join(" ")).toBe(
      "model-serving ai-gateway unity-catalog genie files offline_access"
    );
    // Without status data nothing claims Set or Missing.
    expect(text).not.toMatch(/\bMissing\b|\bSet\b/);
    // Core SPA never names the plugin (Marketplace audit).
    expect(text).not.toMatch(/night[\s_-]?owl/i);
  });

  it("calls a Marketplace build 'Dev deploys only' instead of warning that it is unhealthy", () => {
    render(
      <SetupPanel
        devMode={false}
        setup={{
          ...base,
          unattended_auth: {
            build_variant: "marketplace",
            plugin_paths: [],
            plugin_mode_loaded: false,
            offline_oauth_enabled: false,
            oauth_client_configured: false,
          },
        }}
        omnigent={omnigent}
      />
    );
    const text = card().textContent ?? "";
    expect(text).toContain("Dev deploys only");
    expect(text).not.toMatch(/\bMissing\b|missing|Checked at login/);
    expect(card().querySelector(".codaf-pill.is-warn")).toBeNull();
    expect(text).toContain("build_variant=dev"); // the full list stays visible
  });

  it("counts an installed plugin as satisfying auth_plugin_paths", () => {
    render(
      <SetupPanel
        devMode={false}
        setup={{
          ...base,
          unattended_auth: {
            build_variant: "dev",
            plugin_paths: [],
            plugin_mode_loaded: true,
            offline_oauth_enabled: true,
            oauth_client_configured: true,
          },
        }}
        omnigent={omnigent}
      />
    );
    expect(row("auth_plugin_paths").textContent).toContain("Set");
    expect(row("oauth_app").textContent).toContain("Checked at login");
    expect(card().textContent).toContain("Ready in Terminal");
  });

  it("marks what a dev build is missing without contacting the IdP", () => {
    render(
      <SetupPanel
        devMode={false}
        setup={{
          ...base,
          unattended_auth: {
            build_variant: "dev",
            plugin_paths: [],
            plugin_mode_loaded: false,
            offline_oauth_enabled: false,
            oauth_client_configured: false,
          },
        }}
        omnigent={omnigent}
      />
    );
    for (const name of ["auth_plugin_paths", "enable_offline_oauth", "oauth_client_id"]) {
      expect(row(name).textContent).toContain("Missing");
    }
    expect(row("build_variant").textContent).toContain("Set");
    expect(card().textContent).toContain("3 missing");
  });

  it("names only the missing var on a half-configured dev deploy and shows configured paths", () => {
    render(
      <SetupPanel
        devMode={false}
        setup={{
          ...base,
          unattended_auth: {
            build_variant: "dev",
            plugin_paths: ["extras/some_plugin"],
            plugin_mode_loaded: true,
            offline_oauth_enabled: false,
            oauth_client_configured: true,
          },
        }}
        omnigent={omnigent}
      />
    );
    expect(row("build_variant").textContent).toContain("Set");
    expect(row("auth_plugin_paths").textContent).toContain("auth_plugin_paths=extras/some_plugin");
    expect(row("auth_plugin_paths").textContent).toContain("Set");
    expect(row("enable_offline_oauth").textContent).toContain("Missing");
    expect(row("oauth_client_id").textContent).toContain("Set");
    expect(card().textContent).toContain("1 missing");
  });

  it("says turn it on from the Terminal bar once every var is set and the mode loaded", () => {
    render(
      <SetupPanel
        devMode={false}
        offlineOAuthEnabled
        setup={{
          ...base,
          unattended_auth: {
            build_variant: "dev",
            plugin_paths: ["extras/some_plugin"],
            plugin_mode_loaded: true,
            offline_oauth_enabled: true,
            oauth_client_configured: true,
          },
        }}
        omnigent={omnigent}
      />
    );
    expect(card().textContent).toContain("Ready in Terminal");
    expect(card().textContent).not.toContain("Missing");
  });

  it("flags vars that are set when no mode loaded (check the app logs)", () => {
    render(
      <SetupPanel
        devMode={false}
        setup={{
          ...base,
          unattended_auth: {
            build_variant: "dev",
            plugin_paths: ["extras/some_plugin"],
            plugin_mode_loaded: false,
            offline_oauth_enabled: true,
            oauth_client_configured: true,
          },
        }}
        omnigent={omnigent}
      />
    );
    expect(card().textContent).toContain("Not loaded");
    expect(card().textContent).toContain("app logs");
  });

  it("keeps the offline OAuth pointer for factory runs and points terminal agents below", () => {
    render(<SetupPanel devMode={false} setup={base} omnigent={omnigent} />);
    const db = screen.getByTestId("setup-databricks-card").textContent ?? "";
    expect(db).not.toContain("CODAF_ENABLE_OFFLINE_OAUTH");
    expect(db).toContain("enable_offline_oauth=true");
    expect(db).toContain("oauth_client_id");
    expect(db).toContain("Unattended Terminal Auth");
  });
});
