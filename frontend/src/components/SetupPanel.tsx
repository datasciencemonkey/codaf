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

interface Props {
  setup: SetupStatusData | null;
  omnigent: OmnigentStatusData | null;
  devMode: boolean;
  onStartDeviceCode?: () => void;
  onLogoutGitHub?: () => void;
}

export function SetupPanel({
  setup,
  omnigent,
  devMode,
  onStartDeviceCode,
  onLogoutGitHub,
}: Props) {
  const toolEntries = Object.entries(setup?.tools ?? {});

  return (
    <section className="codaf-section" aria-label="Setup and Auth">
      <div className="codaf-section-head">
        <h2>Setup &amp; Auth</h2>
        <span className="codaf-pill">
          {devMode ? "Dev mode (WebAuthn bypass)" : "Production (WebAuthn required)"}
        </span>
      </div>

      <article className="codaf-item" data-testid="setup-databricks-card">
        <div className="codaf-item-row">
          <div>
            <strong>Databricks U2M Device-Code Session</strong>
            <div>
              Current state: <code>{setup?.databricks_auth_state ?? "unknown"}</code> (CLI floor:{" "}
              <code>{setup?.min_databricks_cli ?? "1.31.0"}</code>)
            </div>
          </div>
          <button type="button" className="btn-primary" onClick={() => onStartDeviceCode?.()}>
            Start Device-Code Login
          </button>
        </div>
      </article>

      <article className="codaf-item" data-testid="setup-github-card">
        <div className="codaf-item-row">
          <div>
            <strong>GitHub In-Memory Session (zero disk / zero workflow scope)</strong>
            <div>
              {setup?.github_authenticated
                ? `Signed in as ${setup.github_login ?? "owner"}`
                : "Not signed in — required only for issue sync and PR publishing"}
            </div>
          </div>
          {setup?.github_authenticated && (
            <button type="button" onClick={() => onLogoutGitHub?.()}>
              Clear GitHub Session
            </button>
          )}
        </div>
      </article>

      <article className="codaf-item" data-testid="setup-omnigent-card">
        <div className="codaf-item-row">
          <div>
            <strong>Opt-In Omnigent Host (Path A Unix Socket)</strong>
            <div>
              {omnigent?.enabled
                ? `Enabled (${omnigent.running ? "running" : "stopped"})`
                : "Disabled by default (set CODAF_ENABLE_OMNIGENT_HOST=true to opt in)"}
            </div>
          </div>
        </div>
      </article>

      <article className="codaf-item" data-testid="setup-tools-card">
        <strong>Container Tooling Checklist</strong>
        <div className="codaf-pref-grid">
          {toolEntries.map(([name, meta]) => (
            <div key={name} className="codaf-pref-box">
              <span className="codaf-pref-label">
                {name} ({meta.required ? "required" : "optional"})
              </span>
              <span className={meta.installed ? "codaf-pill is-ok" : "codaf-pill"}>
                {meta.installed ? `Installed (${meta.binary})` : "Not installed"}
              </span>
            </div>
          ))}
        </div>
      </article>
    </section>
  );
}
