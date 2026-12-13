import { useEffect, useState } from "react";
import { A2UISurface, type A2UIEnvelope } from "./a2ui/A2UISurface";
import { AttentionQueue, type AttentionItem } from "./components/AttentionQueue";
import { PreferencesPanel, type PreferenceItem } from "./components/PreferencesPanel";
import { TerminalView, type TerminalTab } from "./terminal/TerminalView";

type TabId = "attention" | "workspace" | "factories" | "terminal" | "preferences";
type PromptMode = "ask_genie" | "plan_coding";

interface FactorySummary {
  factory_id: string;
  name: string;
  config_version: number;
  config: {
    intent: string;
    repo: string;
    execution_target: string;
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
  const [surface, setSurface] = useState<A2UIEnvelope | null>(null);
  const [actionBanner, setActionBanner] = useState<string | null>(null);

  // Create Factory form state
  const [newFacId, setNewFacId] = useState("");
  const [newFacName, setNewFacName] = useState("");
  const [newFacRepo, setNewFacRepo] = useState("");
  const [newFacIntent, setNewFacIntent] = useState("");

  const mutatingHeaders = (): Record<string, string> => ({
    "Content-Type": "application/json",
    ...(csrfToken ? { "X-CoDAF-CSRF": csrfToken } : {}),
  });

  const refreshLiveState = async () => {
    try {
      const [meR, authR, ghR, attR, facR, runR, prefR, termR] = await Promise.all([
        fetch("/api/me"),
        fetch("/api/auth/status"),
        fetch("/api/github/auth/status"),
        fetch("/api/attention"),
        fetch("/api/factories"),
        fetch("/api/runs"),
        fetch("/api/preferences"),
        fetch("/api/terminal/sessions"),
      ]);
      if (meR.ok) {
        const me = await meR.json();
        setCsrfToken(String(me.csrf_token ?? ""));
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
      const resp = await fetch(endpoint, { method: "POST", headers: mutatingHeaders() });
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
      const resp = await fetch("/api/factories", {
        method: "POST",
        headers: mutatingHeaders(),
        body: JSON.stringify({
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
        }),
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
      const resp = await fetch(
        `/api/tickets/${encodeURIComponent(item.factory_id)}/${item.issue_number}/approve`,
        { method: "POST", headers: mutatingHeaders() }
      );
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
      const resp = await fetch(`/api/runs/${encodeURIComponent(runId)}/input`, {
        method: "POST",
        headers: mutatingHeaders(),
        body: JSON.stringify({ answer }),
      });
      if (resp.ok) {
        setActionBanner(`Recorded answer for ${runId}`);
        await refreshLiveState();
      }
    }
  };

  const handleConfirmPreference = async (prefId: string) => {
    if (isLiveMode && csrfToken) {
      const resp = await fetch(`/api/preferences/${encodeURIComponent(prefId)}/activate`, {
        method: "POST",
        headers: mutatingHeaders(),
      });
      if (resp.ok) {
        setActionBanner(`Activated preference ${prefId}`);
        await refreshLiveState();
      }
    }
  };

  const handlePromotePreference = async (prefId: string) => {
    if (isLiveMode && csrfToken) {
      const resp = await fetch(`/api/preferences/${encodeURIComponent(prefId)}/promote`, {
        method: "POST",
        headers: mutatingHeaders(),
      });
      if (resp.ok) {
        setActionBanner(`Promoted preference ${prefId} to global`);
        await refreshLiveState();
      }
    }
  };

  const handleCreateTerminal = async (sshCommand?: string) => {
    if (isLiveMode && csrfToken) {
      const resp = await fetch("/api/terminal/sessions", {
        method: "POST",
        headers: mutatingHeaders(),
        body: JSON.stringify({ ssh_command: sshCommand ?? null }),
      });
      if (resp.ok) {
        setActionBanner("Started PTY session");
        await refreshLiveState();
      }
    }
  };

  const handleSubmitPrompt = async () => {
    if (!prompt.trim()) return;
    if (isLiveMode && csrfToken) {
      const resp = await fetch("/api/a2ui/turn", {
        method: "POST",
        headers: mutatingHeaders(),
        body: JSON.stringify({
          mode,
          prompt: prompt.trim(),
          factory_id: factories[0]?.factory_id ?? null,
        }),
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
    <main>
      <header>
        <h1>CoDAF — CoDA Factory</h1>
        <p>Control Plane Shell (Marketplace-safe default)</p>
        <div data-testid="status-bar">
          <span>Auth: {authState}</span>
          <span> · GitHub: {githubLogin ?? "Sign in required (in-memory)"}</span>
          <span> · Worker: {paused ? "PAUSED" : "ACTIVE"}</span>
          <button type="button" onClick={() => void handleTogglePause()}>
            {paused ? "Resume Worker" : "Pause Worker"}
          </button>
        </div>
        {actionBanner && (
          <div role="status" data-testid="action-banner">
            {actionBanner}
          </div>
        )}
        <nav aria-label="Control Plane Views">
          <button type="button" onClick={() => setTab("attention")}>
            Attention Queue
          </button>
          <button type="button" onClick={() => setTab("workspace")}>
            A2UI Workspace
          </button>
          <button type="button" onClick={() => setTab("factories")}>
            Factories &amp; Runs
          </button>
          <button type="button" onClick={() => setTab("terminal")}>
            Browser Terminal
          </button>
          <button type="button" onClick={() => setTab("preferences")}>
            Preferences
          </button>
        </nav>
      </header>

      {tab === "attention" && (
        <AttentionQueue
          items={attention}
          onApproveTicket={(item) => void handleApproveTicket(item)}
          onReplyInput={(item, answer) => void handleReplyInput(item, answer)}
        />
      )}

      {tab === "workspace" && (
        <section aria-label="A2UI Dynamic Workspace">
          <h2>A2UI Dynamic Workspace</h2>
          <div role="radiogroup" aria-label="Explicit Mode Switch">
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
          <div>
            <input
              aria-label="Unified CoDAF Prompt"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Ask Genie One or plan coding tickets..."
            />
            <button type="button" onClick={() => void handleSubmitPrompt()}>
              Submit
            </button>
          </div>
          {surface && <A2UISurface envelope={surface} workspaceHost={workspaceHost} />}
        </section>
      )}

      {tab === "factories" && (
        <section aria-label="Factories and Live Runs">
          <h2>Factories ({factories.length}) &amp; Live Runs ({runs.length})</h2>
          <article data-testid="create-factory-form">
            <strong>New Factory</strong>
            <div>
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
              <button type="button" onClick={() => void handleCreateFactory()}>
                Create Factory (WebAuthn)
              </button>
            </div>
          </article>

          {factories.map((f) => (
            <article key={f.factory_id} data-testid={`factory-${f.factory_id}`}>
              <strong>
                {f.name} ({f.factory_id})
              </strong>
              <span>
                Repo: <code>{f.config.repo}</code> · Target: <code>{f.config.execution_target}</code>{" "}
                · v{f.config_version}
              </span>
              <span>Intent: {f.config.intent}</span>
            </article>
          ))}

          {runs.map((r) => (
            <article key={r.run_id} data-testid={`run-${r.run_id}`}>
              <strong>
                Run {r.run_id} · #{r.issue_number} [{r.state}] ({r.target})
              </strong>
              <div>
                <button type="button" onClick={() => void handleStreamRun(r.run_id)}>
                  Stream SSE Transcript
                </button>
                {r.ssh_command && <code>{r.ssh_command}</code>}
              </div>
            </article>
          ))}

          {runTranscript && (
            <article data-testid="run-sse-transcript">
              <strong>Live SSE Transcript ({runTranscript.runId})</strong>
              <pre>{runTranscript.text}</pre>
            </article>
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
    </main>
  );
}
