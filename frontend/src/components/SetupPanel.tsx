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
  unattended_auth?: UnattendedAuthStatus;
}

/** Locally checkable unattended-terminal-auth config from /api/setup/status (#127). */
export interface UnattendedAuthStatus {
  build_variant: string;
  plugin_paths: string[];
  plugin_mode_loaded: boolean;
  offline_oauth_enabled: boolean;
  oauth_client_configured: boolean;
}

// Parity-tested against databricks.yml (tests/test_scope_lists_agree_131.py).
const UNATTENDED_SCOPES = [
  "model-serving",
  "ai-gateway",
  "unity-catalog",
  "genie",
  "files",
  "offline_access",
];
const SESSION_CAP_HOURS = 24;

interface DabVarRow {
  name: string;
  value: string;
  ok: boolean | null;
}

/** Set/Missing only where it can be true: a Marketplace build never loads the plugin at all. */
function checkable(u: UnattendedAuthStatus | undefined): u is UnattendedAuthStatus {
  return Boolean(u) && u?.build_variant !== "marketplace";
}

function dabVarRows(u: UnattendedAuthStatus | undefined): DabVarRow[] {
  const paths = u?.plugin_paths ?? [];
  const c = checkable(u);
  return [
    { name: "build_variant", value: "dev", ok: c ? u.build_variant === "dev" : null },
    {
      name: "auth_plugin_paths",
      value: paths.length > 0 ? paths.join(",") : "extras/<plugin>",
      // An installed (entry-point) plugin loads without a path.
      ok: c ? paths.length > 0 || u.plugin_mode_loaded : null,
    },
    { name: "enable_offline_oauth", value: "true", ok: c ? u.offline_oauth_enabled : null },
    { name: "oauth_client_id", value: "CLIENT_ID", ok: c ? u.oauth_client_configured : null },
  ];
}

function PrereqState({ ok }: { ok: boolean | null }) {
  if (ok === null) return null;
  return <span className={ok ? "codaf-pill is-ok" : "codaf-pill is-warn"}>{ok ? "Set" : "Missing"}</span>;
}

function UnattendedAuthCard({ status }: { status: UnattendedAuthStatus | undefined }) {
  const rows = dabVarRows(status);
  const missing = rows.filter((r) => r.ok === false).length;
  const c = checkable(status);
  let summary: { text: string; tone: "ok" | "warn" | "neutral" } | null = null;
  if (status && !c) summary = { text: "Dev deploys only", tone: "neutral" };
  else if (c && missing > 0) summary = { text: `${missing} missing`, tone: "warn" };
  else if (c && status.plugin_mode_loaded) summary = { text: "Ready in Terminal", tone: "ok" };
  else if (c) summary = { text: "Not loaded", tone: "warn" };
  return (
    <article className="codaf-item" data-testid="setup-unattended-auth-card">
      <div className="codaf-item-row">
        <div className="codaf-item-copy">
          <strong>Unattended Terminal Auth (Optional · dev deploys)</strong>
          <div className="codaf-muted">
            {c && missing === 0 && !status.plugin_mode_loaded
              ? "Every var is set but no unattended mode loaded. Check the app logs (the Browser Terminal must be on)."
              : "Keeps the terminal's CLIs and coding agents signed in while you're away. Once all of this is in place, turn it on from the Terminal bar."}
          </div>
        </div>
        {summary && (
          <span className={summary.tone === "neutral" ? "codaf-pill" : `codaf-pill is-${summary.tone}`}>
            {summary.text}
          </span>
        )}
      </div>
      <ul className="codaf-prereq-list">
        <li className="codaf-muted">
          DAB vars for <code className="codaf-prereq-cmd">databricks bundle deploy -t dev</code>:
        </li>
        {rows.map((r) => (
          <li key={r.name} className="codaf-prereq-row" data-testid={`unattended-prereq-${r.name}`}>
            <code className="codaf-prereq-var">
              <span>{r.name}=</span>
              <wbr />
              <span>{r.value}</span>
            </code>
            <PrereqState ok={r.ok} />
          </li>
        ))}
        <li className="codaf-prereq-row" data-testid="unattended-prereq-oauth_app">
          <span>
            A custom OAuth app that Databricks support has enabled for device code authorization
          </span>
          {c && <span className="codaf-pill">Checked at login</span>}
        </li>
        <li className="codaf-prereq-row" data-testid="unattended-scopes">
          <span>
            Scopes on that app:{" "}
            {UNATTENDED_SCOPES.map((scope, i) => (
              <span key={scope}>
                {i > 0 ? " " : ""}
                <code className="codaf-prereq-scope">{scope}</code>
              </span>
            ))}
          </span>
          {c && <span className="codaf-pill">Checked at login</span>}
        </li>
        <li className="codaf-prereq-row codaf-muted">
          Each session lasts at most {`${SESSION_CAP_HOURS}\u00a0h`}; then sign in again from the Terminal bar.
        </li>
      </ul>
    </article>
  );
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
  offlineOAuthEnabled?: boolean;
  githubConfigured?: boolean;
  githubDeviceFlow?: GitHubDeviceFlowState | null;
  requireWebAuthn?: boolean;
  webauthnActive?: boolean;
  factoryCount?: number;
  passkeyCount?: number;
  passkeyIds?: string[];
  onStartDeviceCode?: () => void;
  onStartGitHubLogin?: () => void;
  onCancelGitHubFlow?: () => void;
  onLogoutGitHub?: () => void;
  onEnrollPasskey?: (setupCode?: string) => void;
  onRevokePasskey?: (credId: string) => void;
}

export function SetupPanel({
  setup,
  omnigent,
  devMode,
  offlineOAuthEnabled = false,
  githubConfigured = true,
  githubDeviceFlow = null,
  requireWebAuthn = false,
  webauthnActive = false,
  factoryCount = 0,
  passkeyCount = 0,
  passkeyIds = [],
  onStartDeviceCode,
  onStartGitHubLogin,
  onCancelGitHubFlow,
  onLogoutGitHub,
  onEnrollPasskey,
  onRevokePasskey,
}: Props) {
  const [setupCode, setSetupCode] = useState("");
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
            {devMode
              ? "Dev mode (WebAuthn bypass)"
              : requireWebAuthn
                ? "Production (Passkey enforced by admin)"
                : webauthnActive
                  ? "Production (Passkey active — opt-in)"
                  : "Production (SSO + OIDC active; Passkey off)"}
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

      <article className="codaf-item" data-testid="setup-passkey-card">
        <div className="codaf-item-row">
          <div className="codaf-item-copy">
            <strong>
              {requireWebAuthn
                ? "Passkey Protection (Touch ID Step-Up)"
                : "Passkey Protection (Optional Touch ID Step-Up)"}
            </strong>
            <div className="codaf-muted">
              {passkeyCount > 0
                ? `${passkeyCount} passkey${passkeyCount === 1 ? "" : "s"} active — Touch ID is required for high-stakes actions (ticket approvals, MCP writes, factory creation, preference promotion, run cancel/retry, GitHub auth, and terminal sessions). Ask Genie & Plan Coding chat never require Touch ID.`
                : requireWebAuthn
                  ? "Admin-enforced: enroll your first passkey below to authorize high-stakes actions. Ask Genie & Plan Coding chat work without Touch ID."
                  : "Off by default — your Databricks SSO + signed OIDC token already protect every request. Enroll a passkey below anytime to add Touch ID confirmation on high-stakes actions (ticket approvals, MCP writes, factory creation, preference promotion, run cancel/retry, GitHub auth, and terminal sessions)."}
            </div>
          </div>
          <span className={webauthnActive ? "codaf-pill is-ok" : "codaf-pill"}>
            {requireWebAuthn
              ? passkeyCount > 0
                ? `Enforced (${passkeyCount})`
                : "Enforced — enroll"
              : passkeyCount > 0
                ? `On (${passkeyCount})`
                : "Off (Opt-In)"}
          </span>
        </div>
        {onEnrollPasskey && (
          <form
            className="codaf-input-row"
            onSubmit={(e) => {
              e.preventDefault();
              onEnrollPasskey(setupCode);
              setSetupCode("");
            }}
          >
            <input
              aria-label="Startup Setup Code"
              placeholder="Startup setup code (required for first passkey)"
              value={setupCode}
              onChange={(e) => setSetupCode(e.target.value)}
            />
            <button type="submit" className="btn-primary">
              <ShieldIcon size={14} />
              <span>{passkeyCount > 0 ? "Add Backup Passkey" : "Turn On Passkey"}</span>
            </button>
          </form>
        )}
        {onRevokePasskey && passkeyIds.length > 0 && (!requireWebAuthn || passkeyIds.length > 1) && (
          <div className="codaf-input-row">
            {passkeyIds.map((cid) => (
              <button
                key={cid}
                type="button"
                onClick={() => onRevokePasskey(cid)}
              >
                {passkeyIds.length === 1 && !requireWebAuthn
                  ? "Turn Off Passkey Protection (Touch ID)"
                  : `Remove Passkey (${cid.slice(0, 8)}…)`}
              </button>
            ))}
          </div>
        )}
      </article>

      <article className="codaf-item" data-testid="setup-databricks-card">
        <div className="codaf-item-row">
          <div className="codaf-item-copy">
            <strong>Databricks Workspace Session</strong>
            <div className="codaf-muted">
              {offlineOAuthEnabled ? (
                <>
                  Offline OAuth enabled · State: <code>{setup?.databricks_auth_state ?? "loading"}</code>{" "}
                  · CLI floor: <code>{setup?.min_databricks_cli ?? "1.31.0"}</code>
                </>
              ) : (
                <>
                  Signed in via Databricks SSO (interactive OBO). Overnight factory runs need
                  offline OAuth (<code className="codaf-prereq-cmd">enable_offline_oauth=true</code>{" "}
                  + <code className="codaf-prereq-cmd">oauth_client_id</code>); for terminal agents,
                  see Unattended Terminal Auth below.
                </>
              )}
            </div>
          </div>
          {offlineOAuthEnabled ? (
            <button type="button" className="btn-primary" onClick={() => onStartDeviceCode?.()}>
              Start Device-Code Login
            </button>
          ) : (
            <span className="codaf-pill is-ok">Connected (SSO)</span>
          )}
        </div>
      </article>

      <UnattendedAuthCard status={setup?.unattended_auth} />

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
                ? `Enabled (${omnigent.running ? "running" : "stopped"}${omnigent.paused_for_auth ? " · paused for auth" : ""}) — lets your Omni agent call CoDAF tools on this workstation over a private local socket.`
                : "Lets your Omni agent call CoDAF tools on this workstation over a private local Unix socket. Off by default (set CODAF_ENABLE_OMNIGENT_HOST=true to opt in)."}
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
