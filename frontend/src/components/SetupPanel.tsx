import { useState } from "react";
import { CheckIcon, ShieldIcon } from "./Icons";

export interface SetupStatusData {
  min_databricks_cli: string;
  databricks_auth_state: string;
  github_authenticated: boolean;
  github_login: string | null;
  tools: Record<
    string,
    { binary: string; required: boolean; min_version: string; installed: boolean; path: string | null }
  >;
}

export interface OmnigentStatusData {
  enabled: boolean;
  running: boolean;
  paused_for_auth: boolean;
  server_url: string | null;
}

export interface GitHubDeviceFlowState {
  flow_id: string;
  user_code: string;
  verification_uri: string;
  interval: number;
  polling: boolean;
  error?: string | null;
}

interface Props {
  setup: SetupStatusData | null;
  omnigent: OmnigentStatusData | null;
  devMode: boolean;
  githubConfigured?: boolean;
  githubDeviceFlow?: GitHubDeviceFlowState | null;
  factoryCount?: number;
  onStartGitHubLogin?: () => void;
  onCancelGitHubFlow?: () => void;
  onLogoutGitHub?: () => void;
}

export function SetupPanel({
  setup,
  omnigent,
  devMode,
  githubConfigured = true,
  githubDeviceFlow = null,
  factoryCount = 0,
  onStartGitHubLogin,
  onCancelGitHubFlow,
  onLogoutGitHub,
}: Props) {
  const [copiedCode, setCopiedCode] = useState(false);
  const toolEntries = Object.entries(setup?.tools ?? {});
  const requiredTools = toolEntries.filter(([, meta]) => meta.required);
  const requiredToolsReady =
    toolEntries.length > 0 && requiredTools.every(([, meta]) => meta.installed);
  const databricksReady =
    setup?.databricks_auth_state === "RUNNING" ||
    setup?.databricks_auth_state === "INTERACTIVE_OBO_ONLY";
  const githubReady = Boolean(setup?.github_authenticated);
  const factoryReady = factoryCount > 0;

  const steps = [
    { label: "Databricks SSO Session", done: databricksReady },
    { label: "GitHub In-Memory Auth", done: githubReady },
    { label: "Required Container Tools", done: requiredToolsReady },
    { label: "Factory Registered", done: factoryReady },
  ];
  const completedSteps = steps.filter((s) => s.done).length;

  return (
    <section className="codaf-section" aria-label="Setup and Auth">
      <div className="codaf-section-head">
        <h2>Setup &amp; Auth</h2>
        <span className={devMode ? "codaf-pill is-warn" : "codaf-pill is-ok"}>
          <ShieldIcon size={13} />
          <span>
            {devMode ? "Dev mode (local owner)" : "Production (SSO + signed OIDC token)"}
          </span>
        </span>
      </div>

      <article className="codaf-item" data-testid="setup-checklist">
        <div className="codaf-item-row">
          <strong>Workstation Readiness</strong>
          <span className="codaf-pill codaf-tabular">
            {completedSteps} / {steps.length} complete
          </span>
        </div>
        <div className="codaf-checklist">
          {steps.map((step) => (
            <div key={step.label} className={`codaf-check-step ${step.done ? "is-done" : ""}`}>
              <span className="codaf-check-dot" aria-hidden="true">
                {step.done ? <CheckIcon size={12} /> : null}
              </span>
              <span>{step.label}</span>
            </div>
          ))}
        </div>
      </article>

      <article className="codaf-item" data-testid="setup-databricks-card">
        <div className="codaf-item-row">
          <div className="codaf-item-copy">
            <strong>Databricks Workspace Session</strong>
            <div className="codaf-muted">
              Signed in via Databricks SSO (interactive OBO). Background runs use{" "}
              <strong>Sign in with secure code</strong> in the header.
            </div>
          </div>
          <span className="codaf-pill is-ok">Connected (SSO)</span>
        </div>
      </article>

      <article className="codaf-item" data-testid="setup-github-card">
        <div className="codaf-item-row">
          <div className="codaf-item-copy">
            <strong>GitHub In-Memory Session (zero disk, zero workflow scope)</strong>
            <div className="codaf-muted">
              {setup?.github_authenticated
                ? `Signed in as ${setup.github_login ?? "owner"}`
                : !githubConfigured
                  ? "GitHub OAuth App not configured yet — set CODAF_GITHUB_CLIENT_ID (an OAuth App with Device Flow enabled) in databricks.yml to enable PR publishing."
                  : "Not signed in — required for issue mirror sync and Git Data API PR publishing."}
            </div>
          </div>
          <div className="codaf-input-row">
            {setup?.github_authenticated ? (
              <button type="button" onClick={() => onLogoutGitHub?.()}>
                Clear GitHub Session
              </button>
            ) : !githubConfigured ? (
              <span className="codaf-pill">Not configured</span>
            ) : (
              onStartGitHubLogin && (
                <button
                  type="button"
                  className="btn-primary"
                  disabled={Boolean(githubDeviceFlow?.polling)}
                  onClick={() => onStartGitHubLogin()}
                >
                  {githubDeviceFlow?.polling ? "Waiting for GitHub…" : "Sign In to GitHub"}
                </button>
              )
            )}
          </div>
        </div>
        {githubDeviceFlow && (
          <div className="codaf-device-flow" data-testid="github-device-flow-box">
            <div className="codaf-item-row">
              <div className="codaf-item-copy">
                <strong>Enter code on GitHub:</strong>{" "}
                <code className="codaf-device-code" data-testid="github-user-code">
                  {githubDeviceFlow.user_code}
                </code>
              </div>
              <div className="codaf-input-row">
                <button
                  type="button"
                  className="btn-xs"
                  onClick={() => {
                    void navigator.clipboard?.writeText?.(githubDeviceFlow.user_code);
                    setCopiedCode(true);
                    setTimeout(() => setCopiedCode(false), 1800);
                  }}
                >
                  {copiedCode ? "Copied" : "Copy Code"}
                </button>
                <a
                  className="codaf-md-link"
                  href={githubDeviceFlow.verification_uri}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  Open {githubDeviceFlow.verification_uri.replace(/^https?:\/\//, "")} ↗
                </a>
                {onCancelGitHubFlow && (
                  <button type="button" className="btn-xs" onClick={() => onCancelGitHubFlow()}>
                    Cancel
                  </button>
                )}
              </div>
            </div>
            <div className="codaf-muted">
              {githubDeviceFlow.error
                ? githubDeviceFlow.error
                : "Polling GitHub automatically — this completes as soon as you approve in your browser."}
            </div>
          </div>
        )}
      </article>

      <article className="codaf-item" data-testid="setup-omnigent-card">
        <div className="codaf-item-row">
          <div className="codaf-item-copy">
            <strong>Omnigent Local Agent Bridge (Optional)</strong>
            <div className="codaf-muted">
              {omnigent?.enabled
                ? `Enabled (${omnigent.running ? "running" : "stopped"}${omnigent.paused_for_auth ? " · paused for auth" : ""}) — lets your Omni agent call PartyFact tools on this workstation over a private local socket.`
                : "Lets your Omni agent call PartyFact tools on this workstation over a private local Unix socket. Off by default (set CODAF_ENABLE_OMNIGENT_HOST=true to opt in)."}
            </div>
          </div>
          <span className={omnigent?.running ? "codaf-pill is-ok" : "codaf-pill"}>
            {omnigent?.running ? "Running" : omnigent?.enabled ? "Stopped" : "Off"}
          </span>
        </div>
      </article>

      <article className="codaf-item" data-testid="setup-tools-card">
        <strong>Container Tooling Checklist</strong>
        <div className="codaf-table-wrap">
          <table className="codaf-table">
            <thead>
              <tr>
                <th>Tool</th>
                <th>Role</th>
                <th>Binary</th>
                <th>Min Version</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {toolEntries.length === 0 ? (
                <tr>
                  <td colSpan={5} className="codaf-muted">
                    Tooling manifest unavailable
                  </td>
                </tr>
              ) : (
                toolEntries.map(([name, meta]) => (
                  <tr key={name}>
                    <td>
                      <strong>{name}</strong>
                    </td>
                    <td>{meta.required ? "Required" : "Optional"}</td>
                    <td>
                      <code>{meta.binary}</code>
                    </td>
                    <td className="codaf-tabular">{meta.min_version}</td>
                    <td>
                      <span className={meta.installed ? "codaf-pill is-ok" : "codaf-pill"}>
                        {meta.installed ? "Installed" : "Not installed"}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </article>
    </section>
  );
}
