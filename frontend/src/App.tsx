import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { A2UISurface, type A2UIEnvelope } from "./a2ui/A2UISurface";
import {
  buildWebAuthnHeader,
  registerPasskey,
  WebAuthnCancelledError,
} from "./auth/webauthn";
import { AttentionQueue, type AttentionItem } from "./components/AttentionQueue";
import { CommandPalette, type PaletteCommand } from "./components/CommandPalette";
import { FactoryCanvas3D } from "./components/FactoryCanvas3D";
import { NoticeBanner } from "./components/NoticeBanner";
import { StatusPill } from "./components/StatusPill";
import { StepUpSheet, type StepUpSheetState } from "./components/StepUpSheet";
import {
  AlertIcon,
  InboxIcon,
  LayersIcon,
  MoonIcon,
  PauseIcon,
  PlayIcon,
  RefreshIcon,
  SearchIcon,
  ShieldIcon,
  SlidersIcon,
  SparkIcon,
  SunIcon,
  TerminalIcon,
} from "./components/Icons";
import {
  PreferencesPanel,
  type NewPreferenceInput,
  type PreferenceItem,
} from "./components/PreferencesPanel";
import {
  SetupPanel,
  type OmnigentStatusData,
  type SetupStatusData,
} from "./components/SetupPanel";
import { loadGsap } from "./motion/gsapMotion";
import { useNavIndicator, useViewReveal } from "./motion/useMotion";
import { TerminalView, type TerminalTab } from "./terminal/TerminalView";

type TabId = "attention" | "workspace" | "factories" | "terminal" | "preferences" | "setup";
type PromptMode = "ask_genie" | "plan_coding";
type LoadState = "loading" | "ready" | "error";
type ThemeMode = "light" | "dark";

const VALID_TABS: readonly TabId[] = [
  "attention",
  "workspace",
  "factories",
  "terminal",
  "preferences",
  "setup",
];

const TAB_TITLES: Record<TabId, string> = {
  attention: "Attention Queue",
  workspace: "A2UI Workspace",
  factories: "Factories & Runs",
  terminal: "Browser Terminal",
  preferences: "Learned Preferences",
  setup: "Setup & Auth",
};

interface FactorySummary {
  factory_id: string;
  name: string;
  config_version: number;
  config: {
    intent: string;
    repo: string;
    execution_target: string;
    engine?: string;
    allowed_paths?: string[];
  };
}

interface RunSummary {
  run_id: string;
  factory_id: string;
  issue_number: number;
  attempt: number;
  target: string;
  state: string;
  pr_url?: string | null;
  report_json?: Record<string, unknown> | null;
  ssh_command?: string | null;
}

interface WorkspaceTurn {
  id: string;
  mode: PromptMode;
  prompt: string;
  envelope: A2UIEnvelope;
}

/** Upsert a streamed A2UI envelope by surface_id so live SSE frames morph one turn in place. */
export function upsertStreamedTurn(
  prev: WorkspaceTurn[],
  env: A2UIEnvelope,
  mode: PromptMode,
  prompt: string
): WorkspaceTurn[] {
  const idx = prev.findIndex((t) => t.id === env.surface_id);
  if (idx >= 0) {
    if (env.envelope_seq < prev[idx].envelope.envelope_seq) return prev;
    const next = [...prev];
    next[idx] = { ...next[idx], envelope: env };
    return next;
  }
  return [...prev, { id: env.surface_id, mode, prompt, envelope: env }];
}

export interface AppProps {
  initialAttention?: AttentionItem[];
  initialPreferences?: PreferenceItem[];
  authState?: string;
  githubLogin?: string | null;
  workspaceHost?: string;
}

function readHashTab(): TabId {
  if (typeof window === "undefined") return "attention";
  const raw = window.location.hash.replace(/^#\/?/, "") as TabId;
  return VALID_TABS.includes(raw) ? raw : "attention";
}

function readInitialTheme(): ThemeMode {
  if (typeof window === "undefined") return "light";
  try {
    const saved = window.localStorage.getItem("codaf-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // Storage unavailable
  }
  return "light";
}

function readInitialFabricCollapsed(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem("codaf-fabric") === "collapsed";
  } catch {
    return false;
  }
}

async function readErrorDetail(resp: Response): Promise<string> {
  try {
    const data = await resp.json();
    if (typeof data?.detail === "string") return data.detail;
  } catch {
    // Ignore non-JSON bodies
  }
  return `Request failed (HTTP ${resp.status})`;
}

export function App({
  initialAttention,
  initialPreferences,
  authState: initialAuthState,
  githubLogin: initialGithubLogin = null,
  workspaceHost: initialWorkspaceHost = "localhost",
}: AppProps) {
  const isLiveMode = initialAttention === undefined && initialPreferences === undefined;
  const [tab, setTabState] = useState<TabId>(() => readHashTab());
  const [theme, setTheme] = useState<ThemeMode>(() => readInitialTheme());
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [fabricCollapsed, setFabricCollapsed] = useState<boolean>(() =>
    readInitialFabricCollapsed()
  );
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("codaf-sidebar-collapsed") === "true";
    } catch {
      return false;
    }
  });
  const toggleSidebar = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem("codaf-sidebar-collapsed", String(next));
      } catch {
        // ignore
      }
      return next;
    });
  }, []);

  const [loadState, setLoadState] = useState<LoadState>(isLiveMode ? "loading" : "ready");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const [mode, setMode] = useState<PromptMode>("ask_genie");
  const [prompt, setPrompt] = useState("");
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const [activeSurfaceId, setActiveSurfaceId] = useState<string | null>(null);
  const [turnElapsedSec, setTurnElapsedSec] = useState(0);
  const [selectedFactoryId, setSelectedFactoryId] = useState<string>("");
  const [submittingTurn, setSubmittingTurn] = useState(false);
  const [turnError, setTurnError] = useState<string | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [turns, setTurns] = useState<WorkspaceTurn[]>([]);

  const [paused, setPaused] = useState(false);
  const [devMode, setDevMode] = useState(true);
  const [requireWebAuthn, setRequireWebAuthn] = useState(false);
  const [webauthnActive, setWebauthnActive] = useState(false);
  const [ownerUser, setOwnerUser] = useState("owner");
  const [passkeyCount, setPasskeyCount] = useState(0);
  const [passkeyIds, setPasskeyIds] = useState<string[]>([]);
  const [stepUpState, setStepUpState] = useState<StepUpSheetState | null>(null);
  const [csrfToken, setCsrfToken] = useState<string>("");
  const [authState, setAuthState] = useState<string>(
    initialAuthState ?? (isLiveMode ? "LOADING" : "RUNNING")
  );
  const [githubLogin, setGithubLogin] = useState<string | null>(initialGithubLogin);
  const [workspaceHost, setWorkspaceHost] = useState<string>(initialWorkspaceHost);
  const [attention, setAttention] = useState<AttentionItem[]>(initialAttention ?? []);
  const [preferences, setPreferences] = useState<PreferenceItem[]>(initialPreferences ?? []);
  const [factories, setFactories] = useState<FactorySummary[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [runTranscript, setRunTranscript] = useState<{
    runId: string;
    lines: string[];
    live: boolean;
  } | null>(null);
  const [terminalTabs, setTerminalTabs] = useState<TerminalTab[]>([]);
  const [setupStatus, setSetupStatus] = useState<SetupStatusData | null>(null);
  const [omnigentStatus, setOmnigentStatus] = useState<OmnigentStatusData | null>(null);
  const [actionBanner, setActionBanner] = useState<{
    tone: "ok" | "err";
    text: string;
  } | null>(null);

  const [newFacId, setNewFacId] = useState("");
  const [newFacName, setNewFacName] = useState("");
  const [newFacRepo, setNewFacRepo] = useState("");
  const [newFacIntent, setNewFacIntent] = useState("");
  const [newFacTarget, setNewFacTarget] = useState<"sandbox" | "in_app">("sandbox");

  const sseRef = useRef<EventSource | null>(null);
  const bannerTimerRef = useRef<number | null>(null);
  const navRef = useRef<HTMLElement | null>(null);
  const navPillRef = useRef<HTMLSpanElement | null>(null);
  const workbenchRef = useRef<HTMLElement | null>(null);
  const topbarTitleRef = useRef<HTMLElement | null>(null);

  // Motion: GSAP arrives as a lazy chunk after first paint, so the first view never animates
  useEffect(() => {
    void loadGsap();
  }, []);
  useEffect(() => {
    if (!submittingTurn) {
      setTurnElapsedSec(0);
      return;
    }
    setTurnElapsedSec(1);
    const id = window.setInterval(() => setTurnElapsedSec((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [submittingTurn]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "b") {
        e.preventDefault();
        toggleSidebar();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleSidebar]);
  useViewReveal(workbenchRef, tab, topbarTitleRef);
  useNavIndicator(navRef, navPillRef, tab);

  const showNotice = useCallback((text: string, tone: "ok" | "err" = "ok") => {
    setActionBanner({ text, tone });
    if (typeof window !== "undefined") {
      if (bannerTimerRef.current !== null) {
        window.clearTimeout(bannerTimerRef.current);
      }
      bannerTimerRef.current = window.setTimeout(() => {
        setActionBanner(null);
      }, 6500);
    }
  }, []);

  const setTab = useCallback((next: TabId) => {
    setTabState(next);
    if (typeof window !== "undefined" && window.location.hash !== `#${next}`) {
      window.history.replaceState(null, "", `#${next}`);
    }
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem("codaf-theme", theme);
    } catch {
      // Ignore storage failures
    }
  }, [theme]);

  const toggleFabric = useCallback(() => setFabricCollapsed((prev) => !prev), []);

  useEffect(() => {
    try {
      window.localStorage.setItem("codaf-fabric", fabricCollapsed ? "collapsed" : "expanded");
    } catch {
      // Ignore storage failures
    }
  }, [fabricCollapsed]);

  useEffect(() => {
    const onHashChange = () => setTabState(readHashTab());
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener("hashchange", onHashChange);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("hashchange", onHashChange);
      window.removeEventListener("keydown", onKeyDown);
      sseRef.current?.close();
    };
  }, []);

  const mutatingHeaders = useCallback(
    async (
      method = "POST",
      pathWithQuery = "",
      rawBody = "",
      actionLabel = "privileged action"
    ): Promise<Record<string, string>> => {
      const base: Record<string, string> = {
        "Content-Type": "application/json",
        ...(csrfToken ? { "X-CoDAF-CSRF": csrfToken } : {}),
      };
      const exemptPaths = new Set([
        "/api/a2ui/turn",
        "/api/a2ui/event",
        "/api/preferences/suggest",
        "/api/tickets/draft",
        "/api/github/auth/poll",
      ]);
      const cleanPath = pathWithQuery.split("?")[0];
      if (!devMode && webauthnActive && pathWithQuery && csrfToken && !exemptPaths.has(cleanPath)) {
        setStepUpState({ status: "waiting", actionLabel });
        try {
          base["X-CoDAF-WebAuthn"] = await buildWebAuthnHeader({
            method,
            pathWithQuery,
            rawBody,
            csrfToken,
          });
          setStepUpState(null);
        } catch (err) {
          if (err instanceof WebAuthnCancelledError) {
            setStepUpState({
              status: "cancelled",
              actionLabel,
              message: err.message,
            });
          } else {
            setStepUpState({
              status: "error",
              actionLabel,
              message: err instanceof Error ? err.message : "Passkey verification failed",
            });
          }
          throw err;
        }
      }
      return base;
    },
    [csrfToken, devMode, webauthnActive]
  );

  const runGuarded = useCallback(async (fn: () => Promise<void>) => {
    try {
      await fn();
    } catch (err) {
      if (err instanceof WebAuthnCancelledError) return;
      showNotice(err instanceof Error ? err.message : "Action failed", "err");
    }
  }, [showNotice]);

  const refreshLiveState = useCallback(async () => {
    setRefreshing(true);
    try {
      const [meR, authR, ghR, attR, facR, runR, prefR, termR, setupR, omniR, workerR, credR] =
        await Promise.all([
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
          fetch("/api/worker/status"),
          fetch("/api/auth/webauthn/credentials"),
        ]);

      if (!meR.ok) {
        throw new Error(await readErrorDetail(meR));
      }

      const me = await meR.json();
      setCsrfToken(String(me.csrf_token ?? ""));
      setDevMode(Boolean(me.dev_mode));
      setRequireWebAuthn(Boolean(me.require_webauthn ?? false));
      setWebauthnActive(Boolean(me.webauthn_active ?? !me.dev_mode));
      if (me.owner_user) setOwnerUser(String(me.owner_user));
      if (me.app_host) setWorkspaceHost(String(me.app_host));
      if (credR.ok) {
        const cr = await credR.json();
        const credsList = Array.isArray(cr.credentials) ? cr.credentials : [];
        setPasskeyCount(Number(cr.count ?? credsList.length));
        setPasskeyIds(
          credsList
            .map((c: { credential_id?: string }) => String(c.credential_id ?? ""))
            .filter(Boolean)
        );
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
        if (typeof att.worker_paused === "boolean") {
          setPaused(att.worker_paused);
        }
      }
      if (workerR.ok) {
        const ws = await workerR.json();
        if (typeof ws.paused === "boolean") {
          setPaused(ws.paused);
        }
      }
      if (facR.ok) {
        const f = await facR.json();
        const list = Array.isArray(f.factories) ? (f.factories as FactorySummary[]) : [];
        setFactories(list);
        if (list.length > 0) {
          setSelectedFactoryId((cur) => cur || list[0].factory_id);
        }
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
      setLoadError(null);
      setLoadState("ready");
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Unable to reach CoDAF backend");
      setLoadState("error");
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    if (isLiveMode && typeof fetch === "function") {
      void refreshLiveState();
    }
  }, [isLiveMode, refreshLiveState]);

  const handleTogglePause = useCallback(async () => {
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
        showNotice(data.paused ? "Worker paused" : "Worker resumed");
        return;
      }
      showNotice(await readErrorDetail(resp), "err");
      return;
    }
    setPaused(nextPaused);
  }, [paused, isLiveMode, csrfToken, mutatingHeaders, showNotice]);

  const handleCreateFactory = async (e: React.FormEvent) => {
    e.preventDefault();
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
          execution_target: newFacTarget,
        },
      });
      const resp = await fetch("/api/factories", {
        method: "POST",
        headers: await mutatingHeaders("POST", "/api/factories", rawBody),
        body: rawBody,
      });
      if (resp.ok) {
        showNotice(`Created factory ${newFacId.trim()}`);
        setNewFacId("");
        setNewFacName("");
        setNewFacRepo("");
        setNewFacIntent("");
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
    }
  };

  const handleStreamRun = useCallback(
    async (runId: string) => {
      if (!isLiveMode) return;
      sseRef.current?.close();
      sseRef.current = null;

      if (typeof EventSource !== "undefined") {
        setRunTranscript({ runId, lines: [], live: true });
        const es = new EventSource(`/api/runs/${encodeURIComponent(runId)}/stream`);
        sseRef.current = es;
        es.addEventListener("run_event", (ev) => {
          const data = String((ev as MessageEvent).data ?? "");
          setRunTranscript((prev) =>
            prev && prev.runId === runId ? { ...prev, lines: [...prev.lines, data] } : prev
          );
        });
        es.onerror = () => {
          es.close();
          if (sseRef.current === es) sseRef.current = null;
          setRunTranscript((prev) => (prev && prev.runId === runId ? { ...prev, live: false } : prev));
        };
        return;
      }

      const resp = await fetch(`/api/runs/${encodeURIComponent(runId)}/stream`);
      if (resp.ok) {
        const text = await resp.text();
        setRunTranscript({ runId, lines: text.split("\n").filter(Boolean), live: false });
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
    },
    [isLiveMode, showNotice]
  );

  const handleCancelRun = async (runId: string) => {
    if (!isLiveMode || !csrfToken) return;
    const path = `/api/runs/${encodeURIComponent(runId)}/cancel`;
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, ""),
    });
    if (resp.ok) {
      showNotice(`Cancelled run ${runId}`);
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
  };

  const handleRetryRun = async (runId: string) => {
    if (!isLiveMode || !csrfToken) return;
    const path = `/api/runs/${encodeURIComponent(runId)}/retry`;
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, ""),
    });
    if (resp.ok) {
      const data = await resp.json();
      showNotice(`Queued retry ${data.run_id} (attempt ${data.attempt})`);
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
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
        showNotice(`Approved ticket #${item.issue_number}`);
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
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
        showNotice(`Recorded answer for ${runId}`);
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
    }
  };

  const handleApproveMcp = async (item: AttentionItem) => {
    const approvalId = item.approval_id ?? item.id;
    if (!isLiveMode || !csrfToken || !item.args_sha256) return;
    const path = `/api/mcp-approvals/${encodeURIComponent(approvalId)}/approve`;
    const rawBody = JSON.stringify({ expected_args_sha256: item.args_sha256 });
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, rawBody),
      body: rawBody,
    });
    if (resp.ok) {
      showNotice(`Executed approved MCP tool ${item.tool_name ?? approvalId}`);
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
  };

  const handleRejectMcp = async (item: AttentionItem) => {
    const approvalId = item.approval_id ?? item.id;
    if (!isLiveMode || !csrfToken) return;
    const path = `/api/mcp-approvals/${encodeURIComponent(approvalId)}/reject`;
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, ""),
    });
    if (resp.ok) {
      showNotice(`Rejected MCP write ${approvalId}`);
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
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
        showNotice(`Activated preference ${prefId}`);
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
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
        showNotice(`Promoted preference ${prefId} to global`);
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
    }
  };

  const handleDeletePreference = async (prefId: string) => {
    if (isLiveMode && csrfToken) {
      const path = `/api/preferences/${encodeURIComponent(prefId)}`;
      const resp = await fetch(path, {
        method: "DELETE",
        headers: await mutatingHeaders("DELETE", path, ""),
      });
      if (resp.ok) {
        showNotice(`Removed preference ${prefId}`);
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
    }
  };

  const handleSuggestPreference = async (input: NewPreferenceInput) => {
    if (isLiveMode && csrfToken) {
      const path = "/api/preferences/suggest";
      const rawBody = JSON.stringify({
        team_id: "default",
        factory_id: input.factory_id,
        pref_key: input.pref_key,
        value_text: input.value_text,
        raw_signal: input.raw_signal,
        source_type: "human_prefer",
      });
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, rawBody),
        body: rawBody,
      });
      if (resp.ok) {
        showNotice(`Quarantined preference "${input.pref_key}" for review`);
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
    }
  };

  const handleCreateTerminal = useCallback(
    async (sshCommand?: string) => {
      if (isLiveMode && csrfToken) {
        const rawBody = JSON.stringify({ ssh_command: sshCommand ?? null });
        const resp = await fetch("/api/terminal/sessions", {
          method: "POST",
          headers: await mutatingHeaders("POST", "/api/terminal/sessions", rawBody),
          body: rawBody,
        });
        if (resp.ok) {
          showNotice("Started PTY session");
          await refreshLiveState();
        } else {
          showNotice(await readErrorDetail(resp), "err");
        }
      }
    },
    [isLiveMode, csrfToken, mutatingHeaders, refreshLiveState, showNotice]
  );

  const handleCloseTerminal = async (sessionId: string) => {
    if (!isLiveMode || !csrfToken) return;
    const path = `/api/terminal/sessions/${encodeURIComponent(sessionId)}`;
    const resp = await fetch(path, {
      method: "DELETE",
      headers: await mutatingHeaders("DELETE", path, ""),
    });
    if (resp.ok) {
      showNotice(`Closed terminal ${sessionId}`);
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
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
        showNotice("Databricks Device-Code login ready");
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
    }
  };

  const handleStartGitHubLogin = async () => {
    if (!isLiveMode || !csrfToken) return;
    const path = "/api/github/auth/start";
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, ""),
    });
    if (resp.ok) {
      const data = await resp.json();
      showNotice(
        `GitHub code ${data.user_code ?? "issued"} — authorize at ${data.verification_uri ?? "github.com/login/device"}`
      );
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
  };

  const handleLogoutGitHub = async () => {
    if (isLiveMode && csrfToken) {
      const path = "/api/github/auth/logout";
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, "", "Clear GitHub session"),
      });
      if (resp.ok) {
        showNotice("Cleared in-memory GitHub session");
        await refreshLiveState();
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
    }
  };

  const handleRevokePasskey = async (credId: string) => {
    if (!isLiveMode || !csrfToken) return;
    const path = `/api/auth/webauthn/credentials/${encodeURIComponent(credId)}`;
    const resp = await fetch(path, {
      method: "DELETE",
      headers: await mutatingHeaders("DELETE", path, "", "Disable passkey"),
    });
    if (resp.ok) {
      showNotice("Passkey removed");
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
  };

  const handleEnrollPasskey = async (setupCode?: string) => {
    if (!isLiveMode || !csrfToken) return;
    setStepUpState({ status: "waiting", actionLabel: "Enroll Passkey" });
    try {
      const res = await registerPasskey({
        ownerUser,
        rpId: workspaceHost,
        csrfToken,
        setupCode,
      });
      setStepUpState(null);
      showNotice(`Enrolled passkey ${res.credential_id.slice(0, 12)}…`);
      await refreshLiveState();
    } catch (err) {
      if (err instanceof WebAuthnCancelledError) {
        setStepUpState({ status: "cancelled", actionLabel: "Enroll Passkey", message: err.message });
      } else {
        setStepUpState({
          status: "error",
          actionLabel: "Enroll Passkey",
          message: err instanceof Error ? err.message : "Passkey enrollment failed",
        });
      }
    }
  };

  const handleSubmitPrompt = async (overridePrompt?: string, overrideMode?: PromptMode) => {
    const cleanPrompt = (overridePrompt ?? prompt).trim();
    const activeMode = overrideMode ?? mode;
    if (!cleanPrompt) return;
    setTurnError(null);

    if (isLiveMode) {
      if (!csrfToken) {
        setTurnError("Session not ready yet. Retry loading CoDAF before submitting a turn.");
        return;
      }
      setSubmittingTurn(true);
      setPendingPrompt(cleanPrompt);
      setPrompt("");
      try {
        const rawBody = JSON.stringify({
          mode: activeMode,
          prompt: cleanPrompt,
          factory_id: selectedFactoryId || factories[0]?.factory_id || null,
          conversation_id: conversationId,
        });
        const resp = await fetch("/api/a2ui/turn", {
          method: "POST",
          headers: await mutatingHeaders("POST", "/api/a2ui/turn", rawBody),
          body: rawBody,
        });
        if (!resp.ok) {
          setTurnError(await readErrorDetail(resp));
          return;
        }
        const data = (await resp.json()) as
          | A2UIEnvelope
          | { status: string; conversation_id?: string; surface_id: string; stream_url: string };

        if ("conversation_id" in data && typeof data.conversation_id === "string" && data.conversation_id) {
          setConversationId(data.conversation_id);
        }
        if ("surface_id" in data && typeof data.surface_id === "string" && data.surface_id) {
          setActiveSurfaceId(data.surface_id);
        }

        const appendEnvelope = (env: A2UIEnvelope) => {
          if (env.conversation_id) {
            setConversationId(env.conversation_id);
          }
          setTurns((prev) => upsertStreamedTurn(prev, env, activeMode, cleanPrompt));
        };

        if (resp.status === 202 && "stream_url" in data && data.stream_url) {
          await new Promise<void>((resolve, reject) => {
            if (typeof EventSource === "undefined") {
              resolve();
              return;
            }
            const es = new EventSource(data.stream_url);
            es.addEventListener("a2ui", (ev: MessageEvent) => {
              try {
                appendEnvelope(JSON.parse(String(ev.data)) as A2UIEnvelope);
              } catch {
                // ignore malformed frame
              }
            });
            es.addEventListener("end", () => {
              es.close();
              resolve();
            });
            es.onerror = () => {
              es.close();
              reject(new Error("A2UI live stream disconnected"));
            };
          });
        } else {
          appendEnvelope(data as A2UIEnvelope);
        }
        setPrompt("");
      } catch (err) {
        setTurnError(err instanceof Error ? err.message : "Network error submitting turn");
      } finally {
        setSubmittingTurn(false);
        setPendingPrompt(null);
        setActiveSurfaceId(null);
      }
      return;
    }

    // Standalone unit-test mode without HTTP server
    const nextSeq = turns.length + 1;
    const env: A2UIEnvelope = {
      envelope_seq: nextSeq,
      surface_id: `surf_local_${nextSeq}`,
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: `surf_local_${nextSeq}`,
          components: [
            {
              id: "root",
              component: "Card",
              props: { title: mode === "ask_genie" ? "Genie One Answer" : "Coding Ticket Draft" },
              children: [
                { id: "m1", component: "Badge", props: { label: mode } },
                { id: "t1", component: "Text", props: { text: cleanPrompt } },
              ],
            },
          ],
        },
      },
    };
    setTurns((prev) => [
      ...prev,
      { id: `${env.surface_id}-${nextSeq}`, mode, prompt: cleanPrompt, envelope: env },
    ]);
    setPrompt("");
  };

  const handleA2UIAction = async (
    envelope: A2UIEnvelope,
    action: string,
    payload: Record<string, unknown>
  ) => {
    if (action === "run_genie_followup" && typeof payload.prompt === "string") {
      const targetMode: PromptMode =
        payload.mode === "plan_coding" || payload.mode === "ask_genie" ? payload.mode : mode;
      setMode(targetMode);
      await handleSubmitPrompt(payload.prompt, targetMode);
      return;
    }
    if (action === "draft_ticket_preview" && Object.keys(payload).length > 0) {
      const summary = Object.entries(payload)
        .filter(([, v]) => v !== "" && v !== undefined && v !== null)
        .map(([k, v]) => `${k}: ${String(v)}`)
        .join(", ");
      if (summary) {
        setMode("plan_coding");
        await handleSubmitPrompt(`Proceed with these scoping choices: ${summary}`, "plan_coding");
        return;
      }
    }
    if (!isLiveMode || !csrfToken) return;
    const path = "/api/a2ui/event";
    const rawBody = JSON.stringify({
      surface_id: envelope.surface_id,
      expected_seq: envelope.envelope_seq,
      action,
      payload,
    });
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, rawBody),
      body: rawBody,
    });
    if (resp.ok) {
      showNotice(`Executed workspace action: ${action}`);
      if (action === "save_preference_suggestion") {
        await refreshLiveState();
      }
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
  };

  const paletteCommands = useMemo<PaletteCommand[]>(() => {
    const cmds: PaletteCommand[] = [
      { id: "nav-attention", group: "View", label: "Attention Queue", run: () => setTab("attention") },
      { id: "nav-workspace", group: "View", label: "A2UI Workspace", run: () => setTab("workspace") },
      { id: "nav-factories", group: "View", label: "Factories & Runs", run: () => setTab("factories") },
      { id: "nav-terminal", group: "View", label: "Browser Terminal", run: () => setTab("terminal") },
      { id: "nav-preferences", group: "View", label: "Preferences", run: () => setTab("preferences") },
      { id: "nav-setup", group: "View", label: "Setup & Auth", run: () => setTab("setup") },
      {
        id: "act-theme",
        group: "Action",
        label: `Switch to ${theme === "light" ? "Dark" : "Light"} Theme`,
        run: () => setTheme((t) => (t === "light" ? "dark" : "light")),
      },
      {
        id: "act-worker",
        group: "Action",
        label: paused ? "Resume Worker" : "Pause Worker",
        run: () => void handleTogglePause(),
      },
      {
        id: "act-term",
        group: "Action",
        label: "Open New Terminal Tab",
        run: () => {
          setTab("terminal");
          void handleCreateTerminal();
        },
      },
      {
        id: "act-refresh",
        group: "Action",
        label: "Refresh Live State",
        run: () => void refreshLiveState(),
      },
      {
        id: "act-fabric",
        group: "Action",
        // No "factory" in the label: typing it must still land on the first Factory entry
        label: fabricCollapsed ? "Show Topology Map" : "Hide Topology Map",
        run: toggleFabric,
      },
      {
        id: "act-sidebar",
        group: "Action",
        label: sidebarCollapsed ? "Expand Sidebar (⌘B)" : "Collapse Sidebar (⌘B)",
        run: toggleSidebar,
      },
    ];
    for (const f of factories) {
      cmds.push({
        id: `fac-${f.factory_id}`,
        group: "Factory",
        label: `${f.name} (${f.config.repo})`,
        run: () => {
          setSelectedFactoryId(f.factory_id);
          setTab("factories");
        },
      });
    }
    return cmds;
  }, [
    factories,
    paused,
    theme,
    fabricCollapsed,
    sidebarCollapsed,
    setTab,
    handleTogglePause,
    handleCreateTerminal,
    refreshLiveState,
    toggleFabric,
    toggleSidebar,
  ]);

  return (
    <div className={`codaf-shell ${sidebarCollapsed ? "is-rail-collapsed" : ""}`}>
      <aside className="codaf-rail" aria-hidden={sidebarCollapsed}>
        <div className="codaf-rail-top">
          <header className="codaf-brand">
            <div className="codaf-brand-row">
              <span className="codaf-mark" aria-hidden="true">
                CF
              </span>
              <h1>CoDAF</h1>
            </div>
            <p className="codaf-subtitle">Control Plane Shell</p>
          </header>

          <nav className="codaf-nav" aria-label="Control Plane Views" ref={navRef}>
            <span className="codaf-nav-indicator" aria-hidden="true" ref={navPillRef} />
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "attention" ? "is-active" : ""}`}
              onClick={() => setTab("attention")}
            >
              <span className="codaf-nav-left">
                <InboxIcon size={15} />
                <span>Attention Queue</span>
              </span>
              <span className="codaf-nav-count" aria-hidden="true">
                {attention.length}
              </span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "workspace" ? "is-active" : ""}`}
              onClick={() => setTab("workspace")}
            >
              <span className="codaf-nav-left">
                <SparkIcon size={15} />
                <span>A2UI Workspace</span>
              </span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "factories" ? "is-active" : ""}`}
              onClick={() => setTab("factories")}
            >
              <span className="codaf-nav-left">
                <LayersIcon size={15} />
                <span>Factories &amp; Runs</span>
              </span>
              <span className="codaf-nav-count" aria-hidden="true">
                {factories.length}
              </span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "terminal" ? "is-active" : ""}`}
              onClick={() => setTab("terminal")}
            >
              <span className="codaf-nav-left">
                <TerminalIcon size={15} />
                <span>Browser Terminal</span>
              </span>
              {terminalTabs.length > 0 && (
                <span className="codaf-nav-count" aria-hidden="true">
                  {terminalTabs.length}
                </span>
              )}
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "preferences" ? "is-active" : ""}`}
              onClick={() => setTab("preferences")}
            >
              <span className="codaf-nav-left">
                <SlidersIcon size={15} />
                <span>Preferences</span>
              </span>
              <span className="codaf-nav-count" aria-hidden="true">
                {preferences.length}
              </span>
            </button>
            <button
              type="button"
              className={`codaf-nav-btn ${tab === "setup" ? "is-active" : ""}`}
              onClick={() => setTab("setup")}
            >
              <span className="codaf-nav-left">
                <ShieldIcon size={15} />
                <span>Setup &amp; Auth</span>
              </span>
            </button>
          </nav>
        </div>

        <div className="codaf-rail-status" data-testid="status-bar">
          <div className="codaf-status-row">
            <StatusPill
              tone={authState === "RUNNING" ? "ok" : authState === "LOADING" ? "neutral" : "warn"}
              value={authState}
            >
              Auth: {authState}
            </StatusPill>
          </div>
          <div className="codaf-status-row">
            <span className="codaf-pill" title={githubLogin ?? "Sign in required"}>
              GitHub: {githubLogin ?? "Sign in required"}
            </span>
          </div>
          <div className="codaf-status-row">
            <StatusPill tone={paused ? "warn" : "ok"} value={paused ? "PAUSED" : "ACTIVE"}>
              Worker: {paused ? "PAUSED" : "ACTIVE"}
            </StatusPill>
          </div>
          <button
            type="button"
            className="codaf-worker-toggle"
            onClick={() => void handleTogglePause()}
          >
            {paused ? <PlayIcon size={13} /> : <PauseIcon size={13} />}
            <span>{paused ? "Resume Worker" : "Pause Worker"}</span>
          </button>
        </div>
      </aside>

      <div className="codaf-main-col">
        <header className="codaf-topbar">
          <div className="codaf-topbar-left">
            <button
              type="button"
              className="btn-icon"
              aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={sidebarCollapsed ? "Expand sidebar (⌘B)" : "Collapse sidebar (⌘B)"}
              data-testid="sidebar-toggle"
              onClick={toggleSidebar}
            >
              <svg
                width="15"
                height="15"
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <rect x="1.75" y="2.25" width="12.5" height="11.5" rx="2" />
                <line x1="6" y1="2.25" x2="6" y2="13.75" />
              </svg>
            </button>
            <strong className="codaf-topbar-title" ref={topbarTitleRef}>
              {TAB_TITLES[tab]}
            </strong>
            <span className="codaf-topbar-meta codaf-tabular">
              {runs.length} {runs.length === 1 ? "run" : "runs"} · {factories.length}{" "}
              {factories.length === 1 ? "factory" : "factories"}
            </span>
          </div>
          <div className="codaf-topbar-actions">
            {devMode && (
              <span
                className="codaf-pill is-warn"
                data-testid="dev-mode-chip"
                title="CODAF_DEV_MODE=true bypasses WebAuthn step-up locally"
              >
                Dev bypass
              </span>
            )}
            <button
              type="button"
              className="codaf-cmd-trigger"
              onClick={() => setPaletteOpen(true)}
            >
              <SearchIcon size={14} />
              <span>Command Palette</span>
              <kbd className="codaf-kbd">⌘K</kbd>
            </button>
            {isLiveMode && (
              <button
                type="button"
                className="btn-icon"
                aria-label="Refresh state"
                disabled={refreshing}
                onClick={() => void refreshLiveState()}
              >
                <RefreshIcon size={15} />
              </button>
            )}
            <button
              type="button"
              className="btn-icon"
              aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
              data-testid="theme-toggle"
              onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
            >
              {theme === "light" ? <MoonIcon size={15} /> : <SunIcon size={15} />}
            </button>
          </div>
        </header>

        <main className="codaf-workbench" ref={workbenchRef}>
          <FactoryCanvas3D
            workerPaused={paused}
            authState={authState}
            githubLogin={githubLogin}
            runs={runs}
            collapsed={fabricCollapsed}
            onToggleCollapsed={toggleFabric}
            suspended={paletteOpen || stepUpState !== null}
          />

          {loadState === "error" && (
            <div role="alert" className="codaf-alert is-error" data-testid="load-error-banner">
              <AlertIcon size={15} />
              <span>Could not sync workstation state: {loadError ?? "Backend unreachable"}.</span>
              <button type="button" onClick={() => void refreshLiveState()}>
                Retry
              </button>
            </div>
          )}

          {actionBanner && (
            <NoticeBanner
              tone={actionBanner.tone}
              text={actionBanner.text}
              onDismiss={() => setActionBanner(null)}
            />
          )}

          {tab === "attention" && (
            <AttentionQueue
              items={attention}
              workspaceHost={workspaceHost}
              loading={loadState === "loading"}
              onApproveTicket={(item) => void handleApproveTicket(item)}
              onReplyInput={(item, answer) => void handleReplyInput(item, answer)}
              onApproveMcp={(item) => void handleApproveMcp(item)}
              onRejectMcp={(item) => void handleRejectMcp(item)}
              onRetryRun={(runId) => void handleRetryRun(runId)}
              onOpenSetup={() => setTab("setup")}
              onInspectRun={(runId) => {
                setTab("factories");
                void handleStreamRun(runId);
              }}
            />
          )}

          {tab === "workspace" && (
            <section className="codaf-section" aria-label="A2UI Dynamic Workspace">
              <div className="codaf-section-head">
                <h2>A2UI Dynamic Workspace</h2>
                <div
                  role="radiogroup"
                  className="codaf-segmented"
                  aria-label="Explicit Mode Switch"
                >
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
                  {turns.length > 0 && (
                    <button
                      type="button"
                      onClick={() => {
                        setTurns([]);
                        setConversationId(null);
                        setTurnError(null);
                      }}
                    >
                      New Thread
                    </button>
                  )}
                </div>
              </div>

              {turnError && (
                <div role="alert" className="codaf-alert is-error" data-testid="turn-error-banner">
                  <AlertIcon size={15} />
                  <span>{turnError}</span>
                </div>
              )}

              {turns.length === 0 && !submittingTurn ? (
                <div className="codaf-empty">
                  <strong>Conversational Workspace ready</strong>
                  <p>
                    Chat back-and-forth in <strong>Ask Genie (Non-Code)</strong> (direct Genie One
                    MCP with clickable citations) or <strong>Plan Coding Task</strong>{" "}
                    (collaborative multi-turn ticket planning on Claude Opus 5.5).
                  </p>
                </div>
              ) : (
                <div className="codaf-thread">
                  {turns.map((t) => (
                    <div key={t.id} className="codaf-turn">
                      <div className="codaf-turn-prompt">
                        <span className="codaf-pill">{t.mode}</span>
                        <span>{t.prompt}</span>
                      </div>
                      <A2UISurface
                        envelope={t.envelope}
                        workspaceHost={workspaceHost}
                        onAction={(act, pay) => void handleA2UIAction(t.envelope, act, pay)}
                      />
                    </div>
                  ))}
                  {submittingTurn && (
                    <div className="codaf-turn">
                      {pendingPrompt &&
                        !(activeSurfaceId && turns.some((t) => t.id === activeSurfaceId)) && (
                          <div className="codaf-turn-prompt">
                            <span className="codaf-pill">{mode}</span>
                            <span>{pendingPrompt}</span>
                          </div>
                        )}
                      <div
                        className="codaf-turn-status"
                        aria-busy="true"
                        aria-label="Running orchestrator"
                      >
                        <span className="codaf-turn-dot" aria-hidden="true" />
                        <span>
                          {mode === "ask_genie"
                            ? `Genie One is searching workspace docs & data… (${turnElapsedSec}s)`
                            : `Claude Opus 5.5 is streaming & planning… (${turnElapsedSec}s)`}
                        </span>
                      </div>
                    </div>
                  )}
                </div>
              )}

              <form
                className="codaf-input-row codaf-chat-composer"
                onSubmit={(e) => {
                  e.preventDefault();
                  void handleSubmitPrompt();
                }}
              >
                {factories.length > 0 && (
                  <select
                    aria-label="Target Factory"
                    className="codaf-select-inline"
                    value={selectedFactoryId || factories[0].factory_id}
                    onChange={(e) => setSelectedFactoryId(e.target.value)}
                  >
                    {factories.map((f) => (
                      <option key={f.factory_id} value={f.factory_id}>
                        {f.name}
                      </option>
                    ))}
                  </select>
                )}
                <input
                  aria-label="Unified CoDAF Prompt"
                  value={prompt}
                  disabled={submittingTurn}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder={
                    turns.length > 0
                      ? "Reply to refine or ask a follow-up..."
                      : mode === "ask_genie"
                        ? "Ask Genie One a read-only data or workspace question..."
                        : "Describe the feature or bug to plan & iterate on coding tickets..."
                  }
                />
                <button type="submit" className="btn-primary" disabled={submittingTurn}>
                  {submittingTurn ? "Working…" : "Submit"}
                </button>
              </form>
            </section>
          )}

          {tab === "factories" && (
            <section className="codaf-section" aria-label="Factories and Live Runs">
              <div className="codaf-section-head">
                <h2>
                  Factories ({factories.length}) &amp; Live Runs ({runs.length})
                </h2>
              </div>

              <form
                className="codaf-item codaf-form-grid"
                data-testid="create-factory-form"
                onSubmit={(e) => void handleCreateFactory(e)}
              >
                <strong>Register a factory</strong>
                <div className="codaf-input-row">
                  <input
                    aria-label="Factory ID"
                    placeholder="Factory ID (e.g. analytics-bot)"
                    value={newFacId}
                    onChange={(e) => setNewFacId(e.target.value)}
                    required
                  />
                  <input
                    aria-label="Factory Name"
                    placeholder="Display Name"
                    value={newFacName}
                    onChange={(e) => setNewFacName(e.target.value)}
                    required
                  />
                  <input
                    aria-label="Factory Repo"
                    placeholder="owner/repo"
                    value={newFacRepo}
                    onChange={(e) => setNewFacRepo(e.target.value)}
                    required
                  />
                </div>
                <div className="codaf-input-row">
                  <input
                    aria-label="Factory Intent"
                    placeholder="Factory intent..."
                    value={newFacIntent}
                    onChange={(e) => setNewFacIntent(e.target.value)}
                    required
                  />
                  <select
                    aria-label="Execution Target"
                    className="codaf-select-inline"
                    value={newFacTarget}
                    onChange={(e) => setNewFacTarget(e.target.value as "sandbox" | "in_app")}
                  >
                    <option value="sandbox">sandbox</option>
                    <option value="in_app">in_app</option>
                  </select>
                  <button type="submit" className="btn-primary">
                    Create Factory (WebAuthn)
                  </button>
                </div>
              </form>

              {factories.map((f) => (
                <article
                  key={f.factory_id}
                  className="codaf-item"
                  data-testid={`factory-${f.factory_id}`}
                >
                  <div className="codaf-item-row">
                    <strong>
                      {f.name} ({f.factory_id})
                    </strong>
                    <span className="codaf-pill">
                      {f.config.execution_target} / {f.config.engine ?? "superpowers"} / v
                      {f.config_version}
                    </span>
                  </div>
                  <div className="codaf-muted">
                    Repository: <code>{f.config.repo}</code>
                  </div>
                  <div>{f.config.intent}</div>
                </article>
              ))}

              {runs.map((r) => (
                <article key={r.run_id} className="codaf-item" data-testid={`run-${r.run_id}`}>
                  <div className="codaf-item-row">
                    <div className="codaf-item-title-group">
                      <strong>
                        Run {r.run_id} (#{r.issue_number})
                      </strong>
                      <span className="codaf-pill">{r.target}</span>
                      <span className="codaf-pill codaf-tabular">attempt {r.attempt}</span>
                    </div>
                    <span
                      className={
                        r.state === "done" || r.state === "in_review"
                          ? "codaf-pill is-ok"
                          : r.state === "failed" || r.state === "needs_human"
                            ? "codaf-pill is-err"
                            : "codaf-pill is-warn"
                      }
                    >
                      {r.state}
                    </span>
                  </div>
                  <div className="codaf-input-row">
                    <button type="button" onClick={() => void handleStreamRun(r.run_id)}>
                      Stream SSE Transcript
                    </button>
                    {["queued", "dispatched", "running", "publishing", "awaiting_input", "paused_auth"].includes(
                      r.state
                    ) && (
                      <button type="button" onClick={() => void handleCancelRun(r.run_id)}>
                        Cancel Run
                      </button>
                    )}
                    {["needs_human", "failed"].includes(r.state) && (
                      <button
                        type="button"
                        className="btn-primary"
                        onClick={() => void handleRetryRun(r.run_id)}
                      >
                        Retry Run
                      </button>
                    )}
                    {r.ssh_command && (
                      <button
                        type="button"
                        onClick={() => {
                          setTab("terminal");
                          void handleCreateTerminal(r.ssh_command ?? undefined);
                        }}
                      >
                        Open Sandbox SSH
                      </button>
                    )}
                    {r.ssh_command && <code>{r.ssh_command}</code>}
                  </div>
                  {r.report_json && (
                    <pre
                      className="codaf-code-pre"
                      data-testid={`run-report-${r.run_id}`}
                    >
                      {`Untrusted Run Report (plain text):\n${JSON.stringify(r.report_json, null, 2)}`}
                    </pre>
                  )}
                </article>
              ))}

              {runTranscript && runTranscript.lines.length === 0 && runTranscript.live && (
                <div className="codaf-skeleton-stack" aria-busy="true" aria-label="Connecting SSE">
                  <div className="codaf-skeleton-row" />
                </div>
              )}

              {runTranscript && (runTranscript.lines.length > 0 || !runTranscript.live) && (
                <div className="codaf-console" data-testid="run-sse-transcript">
                  <div className="codaf-console-bar">
                    <strong>Live SSE Transcript ({runTranscript.runId})</strong>
                    <span>
                      {runTranscript.live ? "streaming · text/event-stream" : "text/event-stream"}
                    </span>
                  </div>
                  <pre>{runTranscript.lines.join("\n")}</pre>
                </div>
              )}
            </section>
          )}

          {tab === "terminal" && (
            <TerminalView
              initialTabs={terminalTabs}
              liveWebSocket={isLiveMode}
              csrfToken={csrfToken}
              devMode={devMode}
              onCreateSession={(cmd) => void runGuarded(() => handleCreateTerminal(cmd))}
              onCloseSession={(sid) => void runGuarded(() => handleCloseTerminal(sid))}
            />
          )}

          {tab === "preferences" && (
            <PreferencesPanel
              preferences={preferences}
              factoryIds={factories.map((f) => f.factory_id)}
              onConfirm={(id) => void runGuarded(() => handleConfirmPreference(id))}
              onPromoteGlobal={(id) => void runGuarded(() => handlePromotePreference(id))}
              onDelete={
                isLiveMode ? (id) => void runGuarded(() => handleDeletePreference(id)) : undefined
              }
              onSuggest={
                isLiveMode ? (inp) => void runGuarded(() => handleSuggestPreference(inp)) : undefined
              }
            />
          )}

          {tab === "setup" && (
            <SetupPanel
              setup={setupStatus}
              omnigent={omnigentStatus}
              devMode={devMode}
              requireWebAuthn={requireWebAuthn}
              webauthnActive={webauthnActive}
              factoryCount={factories.length}
              passkeyCount={passkeyCount}
              passkeyIds={passkeyIds}
              onStartDeviceCode={() => void runGuarded(() => handleStartDeviceCode())}
              onStartGitHubLogin={() => void runGuarded(() => handleStartGitHubLogin())}
              onLogoutGitHub={() => void runGuarded(() => handleLogoutGitHub())}
              onEnrollPasskey={(code) => void handleEnrollPasskey(code)}
              onRevokePasskey={(id) => void runGuarded(() => handleRevokePasskey(id))}
            />
          )}
        </main>
      </div>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        commands={paletteCommands}
      />
      <StepUpSheet state={stepUpState} onDismiss={() => setStepUpState(null)} />
    </div>
  );
}
