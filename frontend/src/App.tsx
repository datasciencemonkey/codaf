import { useEffect, useState } from "react";
import { A2UISurface, type A2UIEnvelope } from "./a2ui/A2UISurface";
import { buildWebAuthnHeader } from "./auth/webauthn";
import { AttentionQueue, type AttentionItem } from "./components/AttentionQueue";
import { PreferencesPanel, type PreferenceItem } from "./components/PreferencesPanel";
import {
  SetupPanel,
  type OmnigentStatusData,
  type SetupStatusData,
} from "./components/SetupPanel";
import { TerminalView, type TerminalTab } from "./terminal/TerminalView";

type TabId = "attention" | "workspace" | "factories" | "terminal" | "preferences" | "setup";
type PromptMode = "ask_genie" | "plan_coding";

interface FactorySummary {
  factory_id: string;
  name: string;
  config_version: number;
  config: {
    intent: string;
    repo: string;
    execution_target: string;
    engine?: string;
  };
}

interface RunSummary {
  run_id: string;
  factory_id: string;
  issue_number: number;
  attempt: number;
  target: string;
  state: string;
  ssh_command?: string | null;
}

export interface AppProps {
  initialAttention?: AttentionItem[];
  initialPreferences?: PreferenceItem[];
  authState?: string;
  githubLogin?: string | null;
  workspaceHost?: string;
}

export function App({
  initialAttention,
  initialPreferences,
  authState: initialAuthState = "RUNNING",
  githubLogin: initialGithubLogin = null,
  workspaceHost: initialWorkspaceHost = "localhost",
}: AppProps) {
  const isLiveMode = initialAttention === undefined && initialPreferences === undefined;
  const [tab, setTab] = useState<TabId>("attention");
  const [mode, setMode] = useState<PromptMode>("ask_genie");
  const [prompt, setPrompt] = useState("");
  const [paused, setPaused] = useState(false);
  const [devMode, setDevMode] = useState(true);
  const [csrfToken, setCsrfToken] = useState<string>("");
  const [authState, setAuthState] = useState<string>(initialAuthState);
  const [githubLogin, setGithubLogin] = useState<string | null>(initialGithubLogin);
  const [workspaceHost, setWorkspaceHost] = useState<string>(initialWorkspaceHost);
  const [attention, setAttention] = useState<AttentionItem[]>(initialAttention ?? []);
  const [preferences, setPreferences] = useState<PreferenceItem[]>(initialPreferences ?? []);
  const [factories, setFactories] = useState<FactorySummary[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [runTranscript, setRunTranscript] = useState<{ runId: string; text: string } | null>(null);
  const [terminalTabs, setTerminalTabs] = useState<TerminalTab[]>([]);
  const [setupStatus, setSetupStatus] = useState<SetupStatusData | null>(null);
  const [omnigentStatus, setOmnigentStatus] = useState<OmnigentStatusData | null>(null);
  const [surface, setSurface] = useState<A2UIEnvelope | null>(null);
  const [actionBanner, setActionBanner] = useState<string | null>(null);

  const [newFacId, setNewFacId] = useState("");
  const [newFacName, setNewFacName] = useState("");
  const [newFacRepo, setNewFacRepo] = useState("");
  const [newFacIntent, setNewFacIntent] = useState("");

  const mutatingHeaders = async (
    method = "POST",
    pathWithQuery = "",
    rawBody = ""
  ): Promise<Record<string, string>> => {
    const base: Record<string, string> = {
      "Content-Type": "application/json",
      ...(csrfToken ? { "X-CoDAF-CSRF": csrfToken } : {}),
    };
    if (!devMode && pathWithQuery && csrfToken) {
      base["X-CoDAF-WebAuthn"] = await buildWebAuthnHeader({
        method,
        pathWithQuery,
        rawBody,
        csrfToken,
      });
    }
    return base;
  };

  const refreshLiveState = async () => {
    try {
      const [meR, authR, ghR, attR, facR, runR, prefR, termR, setupR, omniR] = await Promise.all([
        fetch("/api/me"),
        fetch("/api/auth/status"),
        fetch("/api/github/auth/status"),
        fetch("/api/attention"),
        fetch("/api/factories"),
        fetch("/api/runs"),
        fetch("/api/preferences"),
        fetch("/api/terminal/sessions"),
        fetch("/api/setup/status"),
        fetch("/api/omnigent/status"),
      ]);
      if (meR.ok) {
        const me = await meR.json();
        setCsrfToken(String(me.csrf_token ?? ""));
        setDevMode(Boolean(me.dev_mode));
        if (me.app_host) setWorkspaceHost(String(me.app_host));
      }
      if (authR.ok) {
        const a = await authR.json();
        if (a.auth_state) setAuthState(String(a.auth_state));
      }
      if (ghR.ok) {
        const g = await ghR.json();
        setGithubLogin(g.authenticated ? String(g.login ?? "authenticated") : null);
      }
      if (attR.ok) {
        const att = await attR.json();
        setAttention(Array.isArray(att.items) ? att.items : []);
      }
      if (facR.ok) {
        const f = await facR.json();
        setFactories(Array.isArray(f.factories) ? f.factories : []);
      }
      if (runR.ok) {
        const rr = await runR.json();
        setRuns(Array.isArray(rr.runs) ? rr.runs : []);
      }
      if (prefR.ok) {
        const p = await prefR.json();
        setPreferences(Array.isArray(p.preferences) ? p.preferences : []);
      }
      if (termR.ok) {
        const t = await termR.json();
        setTerminalTabs(Array.isArray(t.sessions) ? t.sessions : []);
      }
      if (setupR.ok) {
        setSetupStatus((await setupR.json()) as SetupStatusData);
      }
      if (omniR.ok) {
        setOmnigentStatus((await omniR.json()) as OmnigentStatusData);
      }
    } catch {
      // Standalone unit-test mode without HTTP server
    }
  };

  useEffect(() => {
    if (isLiveMode && typeof fetch === "function") {
      void refreshLiveState();
    }
  }, [isLiveMode]);

  const handleTogglePause = async () => {
    const nextPaused = !paused;
    if (isLiveMode && csrfToken) {
      const endpoint = nextPaused ? "/api/worker/pause" : "/api/worker/resume";
      const resp = await fetch(endpoint, {
        method: "POST",
        headers: await mutatingHeaders("POST", endpoint, ""),
      });
      if (resp.ok) {
        const data = await resp.json();
        setPaused(Boolean(data.paused));
        return;
      }
    }
    setPaused(nextPaused);
  };

  const handleCreateFactory = async () => {
    if (!newFacId.trim() || !newFacName.trim() || !newFacRepo.trim() || !newFacIntent.trim()) {
      return;
    }
    if (isLiveMode && csrfToken) {
      const rawBody = JSON.stringify({
        factory_id: newFacId.trim(),
        team_id: "default",
        name: newFacName.trim(),
        config: {
          intent: newFacIntent.trim(),
          repo: newFacRepo.trim(),
          default_branch: "main",
          skills: ["superpowers"],
          execution_target: "sandbox",
        },
      });
      const resp = await fetch("/api/factories", {
        method: "POST",
        headers: await mutatingHeaders("POST", "/api/factories", rawBody),
        body: rawBody,
      });
      if (resp.ok) {
        setActionBanner(`Created factory ${newFacId.trim()}`);
        setNewFacId("");
        setNewFacName("");
        setNewFacRepo("");
        setNewFacIntent("");
        await refreshLiveState();
      }
    }
  };

  const handleStreamRun = async (runId: string) => {
    if (!isLiveMode) return;
    const resp = await fetch(`/api/runs/${encodeURIComponent(runId)}/stream`);
    if (resp.ok) {
      const text = await resp.text();
      setRunTranscript({ runId, text });
    }
  };

  const handleApproveTicket = async (item: AttentionItem) => {
    if (isLiveMode && csrfToken && item.factory_id && item.issue_number !== undefined) {
      const path = `/api/tickets/${encodeURIComponent(item.factory_id)}/${item.issue_number}/approve`;
      const rawBody = JSON.stringify({
        expected_body_hash: item.body_hash ?? "",
        expected_paths: item.paths ?? null,
        expected_depends_on: item.depends_on ?? null,
      });
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, rawBody),
        body: rawBody,
      });
      if (resp.ok) {
        setActionBanner(`Approved ticket #${item.issue_number}`);
        await refreshLiveState();
      }
    }
  };

  const handleReplyInput = async (item: AttentionItem, answer: string) => {
    if (!answer.trim()) return;
    const runId = item.run_id ?? item.id;
    if (isLiveMode && csrfToken) {
      const path = `/api/runs/${encodeURIComponent(runId)}/input`;
      const rawBody = JSON.stringify({ answer });
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, rawBody),
        body: rawBody,
      });
      if (resp.ok) {
        setActionBanner(`Recorded answer for ${runId}`);
        await refreshLiveState();
      }
    }
  };

  const handleConfirmPreference = async (prefId: string) => {
    if (isLiveMode && csrfToken) {
      const path = `/api/preferences/${encodeURIComponent(prefId)}/activate`;
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, ""),
      });
      if (resp.ok) {
        setActionBanner(`Activated preference ${prefId}`);
        await refreshLiveState();
      }
    }
  };

  const handlePromotePreference = async (prefId: string) => {
    if (isLiveMode && csrfToken) {
      const path = `/api/preferences/${encodeURIComponent(prefId)}/promote`;
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, ""),
      });
      if (resp.ok) {
        setActionBanner(`Promoted preference ${prefId} to global`);
        await refreshLiveState();
      }
    }
  };

  const handleCreateTerminal = async (sshCommand?: string) => {
    if (isLiveMode && csrfToken) {
      const rawBody = JSON.stringify({ ssh_command: sshCommand ?? null });
      const resp = await fetch("/api/terminal/sessions", {
        method: "POST",
        headers: await mutatingHeaders("POST", "/api/terminal/sessions", rawBody),
        body: rawBody,
      });
      if (resp.ok) {
        setActionBanner("Started PTY session");
        await refreshLiveState();
      }
    }
  };

  const handleStartDeviceCode = async () => {
    if (isLiveMode && csrfToken) {
      const path = "/api/auth/device-code/start";
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, ""),
      });
      if (resp.ok) {
        setActionBanner("Databricks Device-Code login ready");
        await refreshLiveState();
      }
    }
  };

  const handleLogoutGitHub = async () => {
    if (isLiveMode && csrfToken) {
      const path = "/api/github/auth/logout";
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, ""),
      });
      if (resp.ok) {
        setActionBanner("Cleared in-memory GitHub session");
        await refreshLiveState();
      }
    }
  };

  const handleSubmitPrompt = async () => {
    if (!prompt.trim()) return;
    if (isLiveMode && csrfToken) {
      const rawBody = JSON.stringify({
        mode,
        prompt: prompt.trim(),
        factory_id: factories[0]?.factory_id ?? null,
      });
      const resp = await fetch("/api/a2ui/turn", {
        method: "POST",
        headers: await mutatingHeaders("POST", "/api/a2ui/turn", rawBody),
        body: rawBody,
      });
      if (resp.ok) {
        const env = (await resp.json()) as A2UIEnvelope;
        setSurface(env);
        return;
      }
    }
    setSurface({
      envelope_seq: (surface?.envelope_seq ?? 0) + 1,
      surface_id: "surf_local",
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: "surf_local",
          components: [
            {
              id: "root",
              component: "Card",
              props: { title: mode === "ask_genie" ? "Genie One Answer" : "Coding Ticket Draft" },
              children: [
                { id: "m1", component: "Badge", props: { label: mode } },
                { id: "t1", component: "Text", props: { text: prompt.trim() } },
              ],
            },
          ],
        },
      },
    });
  };

  return (
    <div className="codaf-shell">
      <aside className="codaf-rail">
        <div>
          <header className="codaf-brand">
            <div className="codaf-brand-row">
              <span className="codaf-mark" aria-hidden="true">
                CF
              </span>
              <h1>CoDAF</h1>
            </div>
            <p className="codaf-subtitle">Control Plane Shell</p>
          </header>

          <nav className="codaf-nav" aria-label="Control Plane Views">
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "attention" ? "is-active" : ""}`}
              onClick={() => setTab("attention")}
            >
              <span>Attention Queue</span>
              <span className="codaf-nav-count" aria-hidden="true">
                {attention.length}
              </span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "workspace" ? "is-active" : ""}`}
              onClick={() => setTab("workspace")}
            >
              <span>A2UI Workspace</span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "factories" ? "is-active" : ""}`}
              onClick={() => setTab("factories")}
            >
              <span>Factories &amp; Runs</span>
              <span className="codaf-nav-count" aria-hidden="true">
                {factories.length}
              </span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "terminal" ? "is-active" : ""}`}
              onClick={() => setTab("terminal")}
            >
              <span>Browser Terminal</span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "preferences" ? "is-active" : ""}`}
              onClick={() => setTab("preferences")}
            >
              <span>Preferences</span>
              <span className="codaf-nav-count" aria-hidden="true">
                {preferences.length}
              </span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "setup" ? "is-active" : ""}`}
              onClick={() => setTab("setup")}
            >
              <span>Setup &amp; Auth</span>
            </button>
          </nav>
        </div>

        <div className="codaf-rail-status" data-testid="status-bar">
          <div className="codaf-status-row">
            <span className={authState === "RUNNING" ? "codaf-pill is-ok" : "codaf-pill is-warn"}>
              <span className="codaf-dot" />
              Auth: {authState}
            </span>
          </div>
          <div className="codaf-status-row">
            <span className="codaf-pill" title={githubLogin ?? "Sign in required"}>
              GitHub: {githubLogin ?? "Sign in required"}
            </span>
          </div>
          <div className="codaf-status-row">
            <span className={paused ? "codaf-pill is-warn" : "codaf-pill is-ok"}>
              <span className="codaf-dot" />
              Worker: {paused ? "PAUSED" : "ACTIVE"}
            </span>
          </div>
          <button type="button" onClick={() => void handleTogglePause()}>
            {paused ? "Resume Worker" : "Pause Worker"}
          </button>
        </div>
      </aside>

      <main className="codaf-workbench">
        <div className="codaf-kpi-strip" aria-label="Workstation Overview">
          <div className="codaf-kpi">
            <span className="codaf-kpi-label">Awaiting you</span>
            <span className="codaf-kpi-val">{attention.length}</span>
          </div>
          <div className="codaf-kpi">
            <span className="codaf-kpi-label">Factories</span>
            <span className="codaf-kpi-val">{factories.length}</span>
          </div>
          <div className="codaf-kpi">
            <span className="codaf-kpi-label">Runs</span>
            <span className="codaf-kpi-val">{runs.length}</span>
          </div>
          <div className="codaf-kpi">
            <span className="codaf-kpi-label">Preferences</span>
            <span className="codaf-kpi-val">{preferences.length}</span>
          </div>
        </div>

        {actionBanner && (
          <div role="status" className="codaf-banner" data-testid="action-banner">
            {actionBanner}
          </div>
        )}

        {tab === "attention" && (
          <AttentionQueue
            items={attention}
            onApproveTicket={(item) => void handleApproveTicket(item)}
            onReplyInput={(item, answer) => void handleReplyInput(item, answer)}
          />
        )}

        {tab === "workspace" && (
          <section className="codaf-section" aria-label="A2UI Dynamic Workspace">
            <div className="codaf-section-head">
              <h2>A2UI Dynamic Workspace</h2>
              <div role="radiogroup" className="codaf-segmented" aria-label="Explicit Mode Switch">
                <button
                  type="button"
                  aria-pressed={mode === "ask_genie"}
                  onClick={() => setMode("ask_genie")}
                >
                  Ask Genie (Non-Code)
                </button>
                <button
                  type="button"
                  aria-pressed={mode === "plan_coding"}
                  onClick={() => setMode("plan_coding")}
                >
                  Plan Coding Task
                </button>
              </div>
            </div>
            <div className="codaf-input-row">
              <input
                aria-label="Unified CoDAF Prompt"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleSubmitPrompt();
                }}
                placeholder="Ask Genie One a data question or draft coding tickets..."
              />
              <button
                type="button"
                className="btn-primary"
                onClick={() => void handleSubmitPrompt()}
              >
                Submit
              </button>
            </div>
            {surface && <A2UISurface envelope={surface} workspaceHost={workspaceHost} />}
          </section>
        )}

        {tab === "factories" && (
          <section className="codaf-section" aria-label="Factories and Live Runs">
            <div className="codaf-section-head">
              <h2>Factories ({factories.length}) &amp; Live Runs ({runs.length})</h2>
            </div>

            <article className="codaf-item" data-testid="create-factory-form">
              <strong>Register a factory</strong>
              <div className="codaf-input-row">
                <input
                  aria-label="Factory ID"
                  placeholder="Factory ID (e.g. analytics-bot)"
                  value={newFacId}
                  onChange={(e) => setNewFacId(e.target.value)}
                />
                <input
                  aria-label="Factory Name"
                  placeholder="Display Name"
                  value={newFacName}
                  onChange={(e) => setNewFacName(e.target.value)}
                />
                <input
                  aria-label="Factory Repo"
                  placeholder="owner/repo"
                  value={newFacRepo}
                  onChange={(e) => setNewFacRepo(e.target.value)}
                />
                <input
                  aria-label="Factory Intent"
                  placeholder="Factory intent..."
                  value={newFacIntent}
                  onChange={(e) => setNewFacIntent(e.target.value)}
                />
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => void handleCreateFactory()}
                >
                  Create Factory (WebAuthn)
                </button>
              </div>
            </article>

            {factories.map((f) => (
              <article key={f.factory_id} className="codaf-item" data-testid={`factory-${f.factory_id}`}>
                <div className="codaf-item-row">
                  <strong>
                    {f.name} ({f.factory_id})
                  </strong>
                  <span className="codaf-pill">
                    {f.config.execution_target} / {f.config.engine ?? "superpowers"} / v{f.config_version}
                  </span>
                </div>
                <div>
                  Repository: <code>{f.config.repo}</code>
                </div>
                <div>{f.config.intent}</div>
              </article>
            ))}

            {runs.map((r) => (
              <article key={r.run_id} className="codaf-item" data-testid={`run-${r.run_id}`}>
                <div className="codaf-item-row">
                  <strong>
                    Run {r.run_id} (#{r.issue_number})
                  </strong>
                  <span className="codaf-pill">{r.state}</span>
                </div>
                <div className="codaf-input-row">
                  <button type="button" onClick={() => void handleStreamRun(r.run_id)}>
                    Stream SSE Transcript
                  </button>
                  {r.ssh_command && <code>{r.ssh_command}</code>}
                </div>
              </article>
            ))}

            {runTranscript && (
              <div className="codaf-console" data-testid="run-sse-transcript">
                <div className="codaf-console-bar">
                  <strong>Live SSE Transcript ({runTranscript.runId})</strong>
                  <span>text/event-stream</span>
                </div>
                <pre>{runTranscript.text}</pre>
              </div>
            )}
          </section>
        )}

        {tab === "terminal" && (
          <TerminalView
            initialTabs={terminalTabs}
            liveWebSocket={isLiveMode}
            onCreateSession={(cmd) => void handleCreateTerminal(cmd)}
          />
        )}

        {tab === "preferences" && (
          <PreferencesPanel
            preferences={preferences}
            onConfirm={(id) => void handleConfirmPreference(id)}
            onPromoteGlobal={(id) => void handlePromotePreference(id)}
          />
        )}

        {tab === "setup" && (
          <SetupPanel
            setup={setupStatus}
            omnigent={omnigentStatus}
            devMode={devMode}
            onStartDeviceCode={() => void handleStartDeviceCode()}
            onLogoutGitHub={() => void handleLogoutGitHub()}
          />
        )}
      </main>
    </div>
  );
}
