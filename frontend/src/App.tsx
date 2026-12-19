import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { A2UISurface, type A2UIEnvelope } from "./a2ui/A2UISurface";
import {
  buildWebAuthnHeader,
  registerPasskey,
  WebAuthnCancelledError,
} from "./auth/webauthn";
import { SecureCodeSignIn } from "./auth/SecureCodeSignIn";
import { AttentionQueue, type AttentionItem, type BlockedCall } from "./components/AttentionQueue";
import { ChatStarterChips } from "./components/ChatStarterChips";
import { CommandPalette, type PaletteCommand } from "./components/CommandPalette";
import { LiveEventStrip } from "./components/LiveEventStrip";
import { NoticeBanner } from "./components/NoticeBanner";
import { PartyFactMark } from "./components/PartyFactMark";
import {
  RunsPanel,
  parseSseTranscript,
  readEndState,
  type RunFocusRequest,
} from "./components/RunsPanel";
import { StatusPill } from "./components/StatusPill";
import { StepUpSheet, type StepUpSheetState } from "./components/StepUpSheet";
import { ThemeToggle } from "./components/ThemeToggle";
import {
  AlertIcon,
  BellIcon,
  BellOffIcon,
  BookIcon,
  InboxIcon,
  LayersIcon,
  PauseIcon,
  PlayIcon,
  RefreshIcon,
  SearchIcon,
  ShieldIcon,
  SlidersIcon,
  SparkIcon,
  TerminalIcon,
} from "./components/Icons";
import {
  PreferencesPanel,
  type NewPreferenceInput,
  type PreferenceItem,
} from "./components/PreferencesPanel";
import {
  SetupPanel,
  type GitHubDeviceFlowState,
  type OmnigentStatusData,
  type SetupStatusData,
} from "./components/SetupPanel";
import {
  notificationToggleNotice,
  useAttentionNotifications,
  useNotificationPreference,
} from "./hooks/useAttentionNotifications";
import { countUrgentAttention, useAttentionTitle } from "./hooks/useAttentionTitle";
import { launchPrompt, peekChatHandoff, takeChatHandoff } from "./home/handoff";
import { useLiveRefresh } from "./hooks/useLiveRefresh";
import { loadGsap } from "./motion/gsapMotion";
import { useNavIndicator, useViewReveal } from "./motion/useMotion";
import { SkillsView, type SkillsApi } from "./skills/SkillsView";
import { TerminalView, type TerminalTab, type UgTerminalStatus } from "./terminal/TerminalView";
import { derivePhase, statusPollMs } from "./terminal/readiness";

type TabId = "attention" | "workspace" | "factories" | "skills" | "terminal" | "settings";
type SettingsSection = "connections" | "preferences";
type PromptMode = "ask_genie" | "plan_coding";
type LoadState = "loading" | "ready" | "error";
type ThemeMode = "light" | "dark";
/** Fields an action can place the caret in after it switches views. */
type FocusTarget = "composer" | "factory-form";

const VALID_TABS: readonly TabId[] = [
  "attention",
  "workspace",
  "factories",
  "skills",
  "terminal",
  "settings",
];

const TAB_TITLES: Record<TabId, string> = {
  attention: "Attention Queue",
  workspace: "Chat",
  factories: "Factories & Runs",
  skills: "Skills",
  terminal: "Browser Terminal",
  settings: "Settings",
};

const MODE_LABELS: Record<PromptMode, string> = {
  ask_genie: "Ask Genie",
  plan_coding: "Plan Coding",
};

interface ConversationSummary {
  conversation_id: string;
  factory_id: string | null;
  mode: string;
  title: string;
  updated_at: string | null;
}

/** Lowercase hex sha256 of the UTF-8 text, or null where Web Crypto is unavailable. */
async function sha256Hex(text: string): Promise<string | null> {
  if (!globalThis.crypto?.subtle) return null;
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

function fetchWithTimeout(url: string, timeoutMs = 10_000): Promise<Response> {
  if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
    return fetch(url, { signal: AbortSignal.timeout(timeoutMs) });
  }
  return fetch(url);
}

interface FactorySummary {
  factory_id: string;
  name: string;
  config_version: number;
  config: {
    intent: string;
    repo: string;
    execution_target: string;
    /** The agent the worker runs: the live event colours the factory's runs by it (#169). */
    harness?: string;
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
  summary?: string | null;
  title?: string | null;
  last_event_at?: string | null;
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

/** The thread on screen. `view` bumps on every switch (History, New Thread). */
interface ShownThread {
  conversationId: string | null;
  view: number;
}

/** The single in-flight turn, bound to the thread it was sent from (#100). */
interface LiveTurn {
  /** One per submit, so a finished turn's handlers become no-ops. */
  token: number;
  /** Null until the 202 names a fresh thread's conversation. */
  conversationId: string | null;
  view: number;
  mode: PromptMode;
  prompt: string;
  surfaceId: string | null;
  /** Latest streamed card, so reopening the thread mid-flight still shows the turn. */
  lastEnvelope: A2UIEnvelope | null;
}

/** A turn is on screen while its thread is: never switched away from, or reopened from History. */
export function isTurnOnScreen(
  turn: Pick<LiveTurn, "conversationId" | "view">,
  shown: ShownThread
): boolean {
  return (
    turn.view === shown.view ||
    (turn.conversationId !== null && turn.conversationId === shown.conversationId)
  );
}

/** A sent prompt keeps the line breaks typed or pasted into the composer. */
function promptLines(text: string) {
  return text.split("\n").flatMap((line, i) => (i > 0 ? [<br key={i} />, line] : [line]));
}

/** Grow the composer with its text; CSS caps it at six rows, after which it scrolls. */
function fitComposer(box: HTMLTextAreaElement | null) {
  if (!box) return;
  // Empty: the stylesheet's one-row height (a long placeholder must not grow it)
  box.style.height = "";
  if (!box.value) return;
  box.style.height = "auto";
  box.style.height = `${box.scrollHeight + box.offsetHeight - box.clientHeight}px`;
}

export interface AppProps {
  initialAttention?: AttentionItem[];
  initialPreferences?: PreferenceItem[];
  authState?: string;
  githubLogin?: string | null;
  workspaceHost?: string;
}

function readHashRoute(): { tab: TabId; settingsSection: SettingsSection } {
  if (typeof window === "undefined") return { tab: "attention", settingsSection: "connections" };
  const raw = window.location.hash.replace(/^#\/?/, "");
  if (raw === "preferences" || raw === "settings/preferences") {
    return { tab: "settings", settingsSection: "preferences" };
  }
  if (raw === "setup" || raw === "settings/connections") {
    return { tab: "settings", settingsSection: "connections" };
  }
  if (VALID_TABS.includes(raw as TabId)) {
    return { tab: raw as TabId, settingsSection: "connections" };
  }
  return { tab: "attention", settingsSection: "connections" };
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

/** Whether the live event strip (#169) is folded away. */
function readInitialLiveEventCollapsed(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem("codaf-live-event") === "collapsed";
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

const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);

/** Passkey sheet label for Approve & Launch: the ticket plus its estimated spend and path scope. */
function approveTicketLabel(item: AttentionItem): string {
  const paths = item.paths ?? [];
  const details = [
    ...(typeof item.est_usd === "number" ? [`$${item.est_usd.toFixed(2)}`] : []),
    `${paths.length} ${plural(paths.length, "path", "paths")}`,
  ];
  return `Approve & launch ticket ${item.factory_id} #${item.issue_number} (${details.join(", ")})`;
}

type NoticeTone = "ok" | "warn" | "err";

interface Notice {
  text: string;
  tone: NoticeTone;
}

/** The worker as `/api/worker/status` reports it; `online` is null until a heartbeat exists. */
interface WorkerTruth {
  paused: boolean;
  online: boolean | null;
  heartbeatAgeSeconds: number | null;
}

/** Same buckets as the backend's stale_heartbeat summary, so every surface quotes one age. */
function humanizeAge(seconds: number): string {
  if (seconds < 2 * 3600) return `${Math.floor(seconds / 60)} min`;
  if (seconds < 2 * 86400) return `${Math.floor(seconds / 3600)} h`;
  return `${Math.floor(seconds / 86400)} days`;
}

function heartbeatAge(worker: WorkerTruth): string {
  return worker.heartbeatAgeSeconds === null
    ? "stale"
    : `${humanizeAge(worker.heartbeatAgeSeconds)} old`;
}

/** Why a queued run will not start yet; null while the worker should pick it up. */
function workerHold(worker: WorkerTruth): { state: string; until: string } | null {
  if (worker.paused) {
    return { state: "the worker is paused", until: "it starts when you resume the worker" };
  }
  if (worker.online === false) {
    return {
      state: `the factory worker is offline (heartbeat ${heartbeatAge(worker)})`,
      until: "it starts when the worker is back",
    };
  }
  return null;
}

/** Sidebar Worker pill: a pause outranks a stale heartbeat; unknown liveness stays ACTIVE. */
function workerPill(worker: WorkerTruth): {
  value: "PAUSED" | "OFFLINE" | "ACTIVE";
  tone: "ok" | "warn";
  title: string;
} {
  if (worker.paused) {
    return {
      value: "PAUSED",
      tone: "warn",
      title: "Worker paused — queued runs wait until you resume it",
    };
  }
  if (worker.online === false) {
    return {
      value: "OFFLINE",
      tone: "warn",
      title: `Factory worker heartbeat is ${heartbeatAge(worker)} — queued runs will not start`,
    };
  }
  return {
    value: "ACTIVE",
    tone: "ok",
    title:
      worker.online === true
        ? "Factory worker heartbeat is fresh"
        : "Factory worker has not reported a heartbeat yet",
  };
}

function queuedRunNotice(queued: string, worker: WorkerTruth): Notice {
  const hold = workerHold(worker);
  return hold
    ? { text: `${queued}, but ${hold.state}; ${hold.until}.`, tone: "warn" }
    : { text: queued, tone: "ok" };
}

function approvedTicketNotice(
  issueNumber: number,
  launch: { run_id?: string | null; run_state?: string | null; already_active?: boolean },
  worker: WorkerTruth
): Notice {
  if (!launch.run_id) return { text: `Approved #${issueNumber}`, tone: "ok" };
  const run = `Approved #${issueNumber} — run ${launch.run_id}`;
  const hold = workerHold(worker);
  if (launch.already_active) {
    const state = (launch.run_state ?? "active").replace(/_/g, " ");
    const text = `${run} is already ${state} (no duplicate launched)`;
    return hold ? { text: `${text}, but ${hold.state}.`, tone: "warn" } : { text, tone: "ok" };
  }
  return hold
    ? queuedRunNotice(`${run} queued`, worker)
    : { text: `${run} queued for the 6-check Gate`, tone: "ok" };
}

function syncedIssuesNotice(synced: number, needsApproval: number, repo: string): string {
  return (
    `Synced ${synced} open ${plural(synced, "issue", "issues")} from ${repo} — ` +
    `${needsApproval} ${plural(needsApproval, "needs", "need")} approval`
  );
}

export function App({
  initialAttention,
  initialPreferences,
  authState: initialAuthState,
  githubLogin: initialGithubLogin = null,
  workspaceHost: initialWorkspaceHost = "localhost",
}: AppProps) {
  const isLiveMode = initialAttention === undefined && initialPreferences === undefined;
  const initialRoute = useMemo(() => readHashRoute(), []);
  const [tab, setTabState] = useState<TabId>(initialRoute.tab);
  const [settingsSection, setSettingsSection] = useState<SettingsSection>(
    initialRoute.settingsSection
  );
  const [theme, setTheme] = useState<ThemeMode>(() => readInitialTheme());
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [liveEventCollapsed, setLiveEventCollapsed] = useState<boolean>(() =>
    readInitialLiveEventCollapsed()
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

  // A request handed over by the Launch page (design spec §7.4). Launch and App are never
  // mounted together, so it waits outside React; peek here, take it once it is sent below.
  const [launchTurn] = useState(() => (isLiveMode ? peekChatHandoff() : null));
  const [mode, setMode] = useState<PromptMode>(launchTurn ? "plan_coding" : "ask_genie");
  const [prompt, setPrompt] = useState("");
  const [liveTurn, setLiveTurnState] = useState<LiveTurn | null>(null);
  const submittingTurn = liveTurn !== null;
  const [turnElapsedSec, setTurnElapsedSec] = useState(0);
  const [selectedFactoryId, setSelectedFactoryId] = useState<string>("");
  const [turnError, setTurnError] = useState<string | null>(null);
  const [shown, setShownState] = useState<ShownThread>(() => {
    // A launched request opens its own thread, not the one the owner had open last
    if (launchTurn) return { conversationId: null, view: 0 };
    let stored: string | null = null;
    try {
      stored = window.localStorage.getItem("codaf-active-conversation");
    } catch {
      // Storage unavailable
    }
    return { conversationId: stored, view: 0 };
  });
  const conversationId = shown.conversationId;
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [turns, setTurns] = useState<WorkspaceTurn[]>([]);
  // Stream handlers outlive renders, so they read the shown thread and the live turn from refs
  const shownRef = useRef(shown);
  const liveTurnRef = useRef<LiveTurn | null>(null);
  // The last finished turn: a thread reopened as it finished may load a copy saved just before it
  const recentTurnRef = useRef<LiveTurn | null>(null);
  const turnTokenRef = useRef(0);
  // Last History click wins: an earlier, slower load never replaces a newer thread
  const detailReqRef = useRef(0);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const setShown = useCallback((next: ShownThread) => {
    shownRef.current = next;
    setShownState(next);
  }, []);
  const setLiveTurn = useCallback((next: LiveTurn | null) => {
    liveTurnRef.current = next;
    setLiveTurnState(next);
  }, []);
  const showThread = useCallback(
    (convId: string | null, nextTurns: WorkspaceTurn[]) => {
      setShown({ conversationId: convId, view: shownRef.current.view + 1 });
      setTurns(nextTurns);
    },
    [setShown]
  );
  useEffect(() => fitComposer(composerRef.current), [prompt, tab]);

  const [paused, setPaused] = useState(false);
  const [workerOnline, setWorkerOnline] = useState<boolean | null>(null);
  const [workerHeartbeatAgeSeconds, setWorkerHeartbeatAgeSeconds] = useState<number | null>(null);
  const workerTruth: WorkerTruth = {
    paused,
    online: workerOnline,
    heartbeatAgeSeconds: workerHeartbeatAgeSeconds,
  };
  const workerPillState = workerPill(workerTruth);
  const [devMode, setDevMode] = useState(true);
  const [requireWebAuthn, setRequireWebAuthn] = useState(false);
  const [webauthnActive, setWebauthnActive] = useState(false);
  const [wsTicketRequired, setWsTicketRequired] = useState(false);
  const [offlineOAuthEnabled, setOfflineOAuthEnabled] = useState(false);
  const [githubConfigured, setGithubConfigured] = useState(true);
  const [githubDeviceFlow, setGithubDeviceFlow] = useState<GitHubDeviceFlowState | null>(null);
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
    endState?: string | null;
  } | null>(null);
  const [terminalTabs, setTerminalTabs] = useState<TerminalTab[]>([]);
  const [terminalMaxSessions, setTerminalMaxSessions] = useState<number>(2);
  const [ugStatus, setUgStatus] = useState<UgTerminalStatus | null>(null);
  const [ugSettingUp, setUgSettingUp] = useState(false);
  const [setupStatus, setSetupStatus] = useState<SetupStatusData | null>(null);
  const [omnigentStatus, setOmnigentStatus] = useState<OmnigentStatusData | null>(null);
  const [actionBanner, setActionBanner] = useState<Notice | null>(null);

  const [newFacId, setNewFacId] = useState("");
  const [newFacName, setNewFacName] = useState("");
  const [newFacRepo, setNewFacRepo] = useState("");
  const [newFacIntent, setNewFacIntent] = useState("");
  const [newFacTarget, setNewFacTarget] = useState<"sandbox" | "in_app">("sandbox");
  const [syncingFactoryId, setSyncingFactoryId] = useState<string | null>(null);
  // Register a factory sits behind a disclosure once one exists, so runs stay above the fold
  const [factoryFormOpen, setFactoryFormOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const factoryIdInputRef = useRef<HTMLInputElement | null>(null);
  // Actions that switch views place the caret once the target field has mounted
  const [focusRequest, setFocusRequest] = useState<{ target: FocusTarget; seq: number } | null>(
    null
  );
  const requestFocus = useCallback((target: FocusTarget) => {
    setFocusRequest((prev) => ({ target, seq: (prev?.seq ?? 0) + 1 }));
  }, []);
  useEffect(() => {
    if (!focusRequest) return;
    (focusRequest.target === "composer" ? composerRef : factoryIdInputRef).current?.focus();
  }, [focusRequest]);

  const sseRef = useRef<EventSource | null>(null);
  const activeTurnEsRef = useRef<EventSource | null>(null);
  const ghPollTimerRef = useRef<number | null>(null);
  const restoredConvRef = useRef(launchTurn !== null);
  const launchSentRef = useRef(false);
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
      } else if (e.key === "Escape") {
        setMobileNavOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleSidebar]);
  useViewReveal(workbenchRef, tab, topbarTitleRef);
  useNavIndicator(navRef, navPillRef, tab);

  const showNotice = useCallback((text: string, tone: NoticeTone = "ok") => {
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
    setMobileNavOpen(false);
    if (typeof window !== "undefined" && window.location.hash !== `#${next}`) {
      window.history.replaceState(null, "", `#${next}`);
    }
  }, []);

  const openSettings = useCallback((section: SettingsSection) => {
    setSettingsSection(section);
    setTabState("settings");
    if (typeof window !== "undefined") {
      const target = section === "preferences" ? "#settings/preferences" : "#settings";
      if (window.location.hash !== target) {
        window.history.replaceState(null, "", target);
      }
    }
  }, []);

  useEffect(() => {
    try {
      if (conversationId) {
        window.localStorage.setItem("codaf-active-conversation", conversationId);
      } else {
        window.localStorage.removeItem("codaf-active-conversation");
      }
    } catch {
      // Ignore storage failures
    }
  }, [conversationId]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem("codaf-theme", theme);
    } catch {
      // Ignore storage failures
    }
  }, [theme]);

  const toggleLiveEvent = useCallback(() => setLiveEventCollapsed((prev) => !prev), []);

  useEffect(() => {
    try {
      window.localStorage.setItem("codaf-live-event", liveEventCollapsed ? "collapsed" : "expanded");
    } catch {
      // Ignore storage failures
    }
  }, [liveEventCollapsed]);

  useEffect(() => {
    const onHashChange = () => {
      const route = readHashRoute();
      setTabState(route.tab);
      if (route.tab === "settings") {
        setSettingsSection(route.settingsSection);
      }
    };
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
      activeTurnEsRef.current?.close();
      if (ghPollTimerRef.current !== null) {
        window.clearTimeout(ghPollTimerRef.current);
      }
    };
  }, []);

  const mutatingHeaders = useCallback(
    async (
      method: string,
      pathWithQuery: string,
      rawBody: string,
      /** What the passkey sheet says is being authorized: action + target (+ cost/paths) */
      actionLabel: string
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

  // #187: the Skills view does its own reads and sends writes with the same CSRF headers.
  const skillsApi = useMemo<SkillsApi>(
    () => ({
      get: (path) => fetchWithTimeout(path, 30_000),
      send: async (method, path, body) => {
        const raw = body === undefined ? "" : JSON.stringify(body);
        const headers = await mutatingHeaders(method, path, raw, "Skills");
        return fetch(path, { method, headers, body: raw || undefined });
      },
    }),
    [mutatingHeaders]
  );

  const runGuarded = useCallback(async (fn: () => Promise<void>) => {
    try {
      await fn();
    } catch (err) {
      if (err instanceof WebAuthnCancelledError) return;
      showNotice(err instanceof Error ? err.message : "Action failed", "err");
    }
  }, [showNotice]);

  const refreshTerminalSessions = useCallback(async () => {
    try {
      const [termR, ugR] = await Promise.all([
        fetchWithTimeout("/api/terminal/sessions"),
        fetchWithTimeout("/api/terminal/ug/status"),
      ]);
      if (termR.ok) {
        const t = await termR.json();
        setTerminalTabs(Array.isArray(t.sessions) ? t.sessions : []);
        if (typeof t.max_sessions === "number" && t.max_sessions > 0) {
          setTerminalMaxSessions(t.max_sessions);
        }
      }
      if (ugR.ok) {
        setUgStatus((await ugR.json()) as UgTerminalStatus);
      }
    } catch {
      // Ignore transient terminal refresh errors
    }
  }, []);

  // #120: follow background coding-agent provisioning without a manual refresh (3 s), and
  // waiting for the owner's session gently (15 s). #126: re-read every 60 s while Ready, so a
  // lapsed bearer never keeps reading Ready. Off / idle / error: no requests.
  // `null` until the first status read: unknown, never a guess
  const terminalPhase = ugStatus ? derivePhase(ugStatus, ugSettingUp) : null;
  const terminalOff = terminalPhase === "disabled";
  // Unknown (the first read failed): keep trying gently rather than going quiet forever
  const ugPollMs =
    terminalPhase === null && !ugSettingUp
      ? 15000
      : statusPollMs(terminalPhase ?? "provisioning");
  useEffect(() => {
    if (!isLiveMode || !ugPollMs) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void (async () => {
        try {
          const r = await fetchWithTimeout("/api/terminal/ug/status");
          if (r.ok && !cancelled) setUgStatus((await r.json()) as UgTerminalStatus);
        } catch {
          // Transient; the next tick retries
        }
      })();
    }, ugPollMs);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [isLiveMode, ugPollMs]);

  const refreshConversations = useCallback(async () => {
    try {
      const r = await fetchWithTimeout("/api/a2ui/conversations");
      if (r.ok) {
        const data = await r.json();
        setConversations(Array.isArray(data.conversations) ? data.conversations : []);
      }
    } catch {
      // Ignore transient conversation list errors
    }
  }, []);

  const loadConversationDetail = useCallback(
    async (convId: string) => {
      const req = ++detailReqRef.current;
      try {
        const r = await fetchWithTimeout(
          `/api/a2ui/conversations/${encodeURIComponent(convId)}`
        );
        if (req !== detailReqRef.current) return;
        if (!r.ok) {
          // A remembered thread that no longer exists falls back to a fresh one
          if (r.status === 404 && shownRef.current.conversationId === convId) {
            showThread(null, []);
          } else {
            showNotice("Could not load conversation history", "err");
          }
          return;
        }
        const data = (await r.json()) as {
          conversation_id: string;
          mode?: string;
          turns?: Array<{
            surface_id: string;
            mode?: string;
            prompt?: string;
            envelope: A2UIEnvelope;
          }>;
        };
        if (req !== detailReqRef.current) return;
        let restored: WorkspaceTurn[] = (data.turns ?? []).map((t) => ({
          id: t.surface_id,
          mode: t.mode === "plan_coding" ? "plan_coding" : "ask_genie",
          prompt: t.prompt ?? "",
          envelope: t.envelope,
        }));
        // A running turn is saved only when it ends, and one that just ended may be missing from
        // this response too: keep its live card (same surface_id, so a saved copy is not doubled)
        const live = liveTurnRef.current ?? recentTurnRef.current;
        if (live?.lastEnvelope && live.conversationId === data.conversation_id) {
          restored = upsertStreamedTurn(restored, live.lastEnvelope, live.mode, live.prompt);
        }
        showThread(data.conversation_id, restored);
        // The composer continues in the mode of the thread's last turn
        const lastMode = restored.length > 0 ? restored[restored.length - 1].mode : data.mode;
        if (lastMode === "plan_coding" || lastMode === "ask_genie") {
          setMode(lastMode);
        }
        setTurnError(null);
      } catch {
        if (req === detailReqRef.current) {
          showNotice("Could not load conversation history", "err");
        }
      }
    },
    [showNotice, showThread]
  );

  // Bumped by every full refresh so a slower background poll never overwrites newer state
  const liveStateGenRef = useRef(0);

  // One reading of /api/worker/status for the pill and launch notices (#107)
  const applyWorkerStatus = useCallback(
    (ws: { paused?: unknown; online?: unknown; heartbeat_age_seconds?: unknown }) => {
      if (typeof ws.paused === "boolean") setPaused(ws.paused);
      setWorkerOnline(typeof ws.online === "boolean" ? ws.online : null);
      setWorkerHeartbeatAgeSeconds(
        typeof ws.heartbeat_age_seconds === "number" ? ws.heartbeat_age_seconds : null
      );
    },
    []
  );

  const refreshLiveState = useCallback(async () => {
    liveStateGenRef.current += 1;
    setRefreshing(true);
    try {
      const settled = await Promise.allSettled([
        fetchWithTimeout("/api/me"),
        fetchWithTimeout("/api/auth/status"),
        fetchWithTimeout("/api/github/auth/status"),
        fetchWithTimeout("/api/attention"),
        fetchWithTimeout("/api/factories"),
        fetchWithTimeout("/api/runs"),
        fetchWithTimeout("/api/preferences"),
        fetchWithTimeout("/api/terminal/sessions"),
        fetchWithTimeout("/api/setup/status"),
        fetchWithTimeout("/api/omnigent/status"),
        fetchWithTimeout("/api/worker/status"),
        fetchWithTimeout("/api/auth/webauthn/credentials"),
        fetchWithTimeout("/api/a2ui/conversations"),
        fetchWithTimeout("/api/terminal/ug/status"),
      ]);

      const okResp = (idx: number): Response | null => {
        const item = settled[idx];
        return item && item.status === "fulfilled" && item.value.ok ? item.value : null;
      };

      const meOutcome = settled[0];
      if (meOutcome.status !== "fulfilled") {
        throw meOutcome.reason instanceof Error
          ? meOutcome.reason
          : new Error("Unable to reach /api/me");
      }
      if (!meOutcome.value.ok) {
        throw new Error(await readErrorDetail(meOutcome.value));
      }

      const me = await meOutcome.value.json();
      setCsrfToken(String(me.csrf_token ?? ""));
      setDevMode(Boolean(me.dev_mode));
      setRequireWebAuthn(Boolean(me.require_webauthn ?? false));
      const waActive = Boolean(me.webauthn_active ?? !me.dev_mode);
      setWebauthnActive(waActive);
      setWsTicketRequired(Boolean(me.ws_ticket_required ?? waActive));
      if (me.owner_user) setOwnerUser(String(me.owner_user));
      if (me.app_host) setWorkspaceHost(String(me.app_host));

      const credR = okResp(11);
      if (credR) {
        const cr = await credR.json();
        const credsList = Array.isArray(cr.credentials) ? cr.credentials : [];
        setPasskeyCount(Number(cr.count ?? credsList.length));
        setPasskeyIds(
          credsList
            .map((c: { credential_id?: string }) => String(c.credential_id ?? ""))
            .filter(Boolean)
        );
      }

      const authR = okResp(1);
      if (authR) {
        const a = await authR.json();
        if (a.auth_state) setAuthState(String(a.auth_state));
        if (typeof a.offline_oauth_enabled === "boolean") {
          setOfflineOAuthEnabled(a.offline_oauth_enabled);
        }
      }
      const ghR = okResp(2);
      if (ghR) {
        const g = await ghR.json();
        setGithubLogin(g.authenticated ? String(g.login ?? "authenticated") : null);
        if (typeof g.configured === "boolean") {
          setGithubConfigured(g.configured);
        }
      }
      const attR = okResp(3);
      if (attR) {
        const att = await attR.json();
        setAttention(Array.isArray(att.items) ? att.items : []);
        if (typeof att.worker_paused === "boolean") {
          setPaused(att.worker_paused);
        }
      }
      const workerR = okResp(10);
      if (workerR) {
        applyWorkerStatus(await workerR.json());
      }
      const facR = okResp(4);
      if (facR) {
        const f = await facR.json();
        const list = Array.isArray(f.factories) ? (f.factories as FactorySummary[]) : [];
        setFactories(list);
        if (list.length > 0) {
          setSelectedFactoryId((cur) => cur || list[0].factory_id);
        }
      }
      const runR = okResp(5);
      if (runR) {
        const rr = await runR.json();
        setRuns(Array.isArray(rr.runs) ? rr.runs : []);
      }
      const prefR = okResp(6);
      if (prefR) {
        const p = await prefR.json();
        setPreferences(Array.isArray(p.preferences) ? p.preferences : []);
      }
      const termR = okResp(7);
      if (termR) {
        const t = await termR.json();
        setTerminalTabs(Array.isArray(t.sessions) ? t.sessions : []);
        if (typeof t.max_sessions === "number" && t.max_sessions > 0) {
          setTerminalMaxSessions(t.max_sessions);
        }
      }
      const setupR = okResp(8);
      if (setupR) {
        setSetupStatus((await setupR.json()) as SetupStatusData);
      }
      const omniR = okResp(9);
      if (omniR) {
        setOmnigentStatus((await omniR.json()) as OmnigentStatusData);
      }
      const convR = okResp(12);
      if (convR) {
        const cv = await convR.json();
        setConversations(Array.isArray(cv.conversations) ? cv.conversations : []);
      }
      const ugR = okResp(13);
      if (ugR) {
        setUgStatus((await ugR.json()) as UgTerminalStatus);
      }
      setLoadError(null);
      setLoadState("ready");
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Unable to reach PartyFact backend");
      setLoadState("error");
    } finally {
      setRefreshing(false);
    }
  }, [applyWorkerStatus]);

  useEffect(() => {
    if (isLiveMode && typeof fetch === "function") {
      void refreshLiveState();
    }
  }, [isLiveMode, refreshLiveState]);

  // Pinned-tab poll (#96): only the cheap, fast-moving slices. It never touches loadState,
  // loadError or any draft/chat/form state, and it rejects on a network or 5xx blip so
  // useLiveRefresh shows "Reconnecting…" and backs off instead of an error page.
  const refreshBackgroundState = useCallback(async (signal: AbortSignal) => {
    const gen = liveStateGenRef.current;
    const responses = await Promise.all([
      fetchWithTimeout("/api/attention"),
      fetchWithTimeout("/api/runs"),
      fetchWithTimeout("/api/worker/status"),
    ]);
    const failed = responses.find((r) => r.status >= 500);
    if (failed) throw new Error(`Background refresh failed (HTTP ${failed.status})`);
    const [att, rr, ws] = await Promise.all(responses.map((r) => (r.ok ? r.json() : null)));
    if (signal.aborted || gen !== liveStateGenRef.current) return;
    if (att) {
      setAttention(Array.isArray(att.items) ? att.items : []);
      if (typeof att.worker_paused === "boolean") setPaused(att.worker_paused);
    }
    if (rr) setRuns(Array.isArray(rr.runs) ? rr.runs : []);
    if (ws) applyWorkerStatus(ws);
  }, [applyWorkerStatus]);

  const { enabled: notificationsEnabled, toggle: toggleNotifications } =
    useNotificationPreference();
  const { reconnecting } = useLiveRefresh(refreshBackgroundState, {
    intervalMs: 15_000,
    enabled: isLiveMode && loadState === "ready",
    // Opted-in pings need fresh attention while the owner is in another tab
    pollWhileHidden: notificationsEnabled,
  });
  const urgentAttentionCount = useMemo(() => countUrgentAttention(attention), [attention]);
  useAttentionTitle(urgentAttentionCount);
  const focusAttention = useCallback(() => setTab("attention"), [setTab]);
  useAttentionNotifications({
    items: attention,
    enabled: notificationsEnabled,
    onFocusAttention: focusAttention,
    ready: loadState === "ready",
  });
  const handleToggleNotifications = useCallback(async () => {
    const notice = notificationToggleNotice(await toggleNotifications());
    showNotice(notice.text, notice.tone);
  }, [toggleNotifications, showNotice]);

  // Restore last active Lakebase conversation once after live state loads (B3)
  useEffect(() => {
    if (
      isLiveMode &&
      loadState === "ready" &&
      !restoredConvRef.current &&
      conversationId &&
      turns.length === 0
    ) {
      restoredConvRef.current = true;
      void loadConversationDetail(conversationId);
    }
  }, [isLiveMode, loadState, conversationId, turns.length, loadConversationDetail]);

  // Send the Launch request through the one chat submit path, once the session is ready.
  // handleSubmitPrompt is left out of the deps: it is rebuilt every render, and the ref guard
  // makes this run once whatever the render that reaches "ready".
  useEffect(() => {
    if (!launchTurn || launchSentRef.current || loadState !== "ready" || !csrfToken) return;
    launchSentRef.current = true;
    takeChatHandoff();
    const text = launchPrompt(launchTurn);
    void runGuarded(async () => {
      await handleSubmitPrompt(text, "plan_coding");
      // Not accepted (no conversation was opened for it): keep the request in the composer
      if (shownRef.current.conversationId === null) setPrompt((current) => current || text);
    });
  }, [launchTurn, loadState, csrfToken]);

  const handleTogglePause = useCallback(async () => {
    const nextPaused = !paused;
    if (isLiveMode && csrfToken) {
      const endpoint = nextPaused ? "/api/worker/pause" : "/api/worker/resume";
      const resp = await fetch(endpoint, {
        method: "POST",
        headers: await mutatingHeaders(
          "POST",
          endpoint,
          "",
          nextPaused ? "Pause the factory worker" : "Resume the factory worker"
        ),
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
        headers: await mutatingHeaders(
          "POST",
          "/api/factories",
          rawBody,
          `Create factory ${newFacId.trim()} (${newFacRepo.trim()})`
        ),
        body: rawBody,
      });
      if (resp.ok) {
        showNotice(`Created factory ${newFacId.trim()}`);
        setFactoryFormOpen(false);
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

  // Inspect Stream (#101): the run card RunsPanel scrolls into view and focuses (bump seq to repeat)
  const [runFocus, setRunFocus] = useState<RunFocusRequest | null>(null);

  const handleStreamRun = useCallback(
    async (runId: string) => {
      if (!isLiveMode) return;
      sseRef.current?.close();
      sseRef.current = null;
      setRunTranscript({ runId, lines: [], live: true });
      const settle = (endState: string | null) =>
        setRunTranscript((prev) =>
          prev && prev.runId === runId ? { ...prev, live: false, endState } : prev
        );

      if (typeof EventSource !== "undefined") {
        const es = new EventSource(`/api/runs/${encodeURIComponent(runId)}/stream`);
        sseRef.current = es;
        es.addEventListener("run_event", (ev) => {
          const data = String((ev as MessageEvent).data ?? "");
          setRunTranscript((prev) =>
            prev && prev.runId === runId ? { ...prev, lines: [...prev.lines, data] } : prev
          );
        });
        // `event: end` carries the final run state; close before the browser auto-reconnects
        es.addEventListener("end", (ev) => {
          es.close();
          if (sseRef.current === es) sseRef.current = null;
          settle(readEndState(String((ev as MessageEvent).data ?? "")));
        });
        es.onerror = () => {
          es.close();
          if (sseRef.current === es) sseRef.current = null;
          settle(null);
        };
        return;
      }

      try {
        const resp = await fetch(`/api/runs/${encodeURIComponent(runId)}/stream`);
        if (resp.ok) {
          const { lines, endState } = parseSseTranscript(await resp.text());
          setRunTranscript((prev) =>
            prev && prev.runId === runId ? { runId, lines, live: false, endState } : prev
          );
        } else {
          settle(null);
          showNotice(await readErrorDetail(resp), "err");
        }
      } catch (err) {
        settle(null);
        throw err;
      }
    },
    [isLiveMode, showNotice]
  );

  const handleHideTranscript = useCallback(() => {
    sseRef.current?.close();
    sseRef.current = null;
    setRunTranscript(null);
  }, []);

  const handleCancelRun = async (runId: string) => {
    if (!isLiveMode || !csrfToken) return;
    const path = `/api/runs/${encodeURIComponent(runId)}/cancel`;
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, "", `Cancel run ${runId}`),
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
      headers: await mutatingHeaders("POST", path, "", `Retry run ${runId}`),
    });
    if (resp.ok) {
      const data = await resp.json();
      const notice = queuedRunNotice(
        `Queued retry ${data.run_id} (attempt ${data.attempt})`,
        workerTruth
      );
      showNotice(notice.text, notice.tone);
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
        headers: await mutatingHeaders("POST", path, rawBody, approveTicketLabel(item)),
        body: rawBody,
      });
      if (resp.ok) {
        const data = (await resp.json()) as {
          run_id?: string | null;
          run_state?: string | null;
          already_active?: boolean;
        };
        const notice = approvedTicketNotice(item.issue_number, data, workerTruth);
        showNotice(notice.text, notice.tone);
      } else if (resp.status === 409) {
        showNotice("Ticket changed since review — refresh and re-inspect before approving", "err");
      } else {
        showNotice(await readErrorDetail(resp), "err");
      }
      // A 409 means GitHub moved under the reviewer: reload so the card shows the new hash/paths
      await refreshLiveState();
    }
  };

  // A callback (not a fresh closure per render) because the ⌘K palette's memoized commands call it
  const handleSyncFactory = useCallback(async (factory: FactorySummary) => {
    if (!isLiveMode || !csrfToken) return;
    const path = `/api/github/factories/${encodeURIComponent(factory.factory_id)}/sync`;
    setSyncingFactoryId(factory.factory_id);
    try {
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders(
          "POST",
          path,
          "",
          `Sync GitHub issues for ${factory.factory_id} (${factory.config.repo})`
        ),
      });
      if (!resp.ok) {
        showNotice(await readErrorDetail(resp), "err");
        return;
      }
      const data = (await resp.json()) as {
        repo?: string;
        synced?: number;
        needs_approval?: number;
      };
      showNotice(
        syncedIssuesNotice(
          Number(data.synced ?? 0),
          Number(data.needs_approval ?? 0),
          data.repo ?? factory.config.repo
        )
      );
      await refreshLiveState();
    } finally {
      setSyncingFactoryId(null);
    }
  }, [isLiveMode, csrfToken, mutatingHeaders, showNotice, refreshLiveState]);

  const handleReplyInput = async (item: AttentionItem, answer: string) => {
    if (!answer.trim()) return;
    const runId = item.run_id ?? item.id;
    if (isLiveMode && csrfToken) {
      const path = `/api/runs/${encodeURIComponent(runId)}/input`;
      const rawBody = JSON.stringify({ answer });
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, rawBody, `Answer agent question on ${runId}`),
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
    // No service, no approval (#184): the backend never falls back to a default service
    if (!isLiveMode || !csrfToken || !item.args_sha256 || !item.mcp_service) return;
    const path = `/api/mcp-approvals/${encodeURIComponent(approvalId)}/approve`;
    const rawBody = JSON.stringify({
      expected_args_sha256: item.args_sha256,
      expected_mcp_service: item.mcp_service,
    });
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders(
        "POST",
        path,
        rawBody,
        `Execute MCP tool ${item.tool_name ?? approvalId} on ${item.mcp_service}`
      ),
      body: rawBody,
    });
    if (resp.ok) {
      showNotice(`Executed approved MCP tool ${item.tool_name ?? approvalId}`);
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
  };

  const handleApproveProposal = async (item: AttentionItem) => {
    if (!isLiveMode || !csrfToken || item.intake_id === undefined) return;
    const tickets = item.tickets ?? [];
    const path = `/api/proposals/${item.intake_id}/approve`;
    // Every ticket at the hash, paths and dependencies the owner just read (all or none)
    const rawBody = JSON.stringify({
      tickets: tickets.map((t) => ({
        issue_number: t.issue_number,
        expected_body_hash: t.body_hash,
        expected_paths: t.paths,
        expected_depends_on: t.depends_on,
      })),
    });
    const label =
      `Approve & launch proposal for ${item.factory_id}: ` +
      tickets.map((t) => `#${t.issue_number}`).join(", ");
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, rawBody, label),
      body: rawBody,
    });
    if (resp.ok) {
      const data = (await resp.json()) as { tickets?: { run_id?: string | null }[] };
      const runs = (data.tickets ?? []).filter((t) => t.run_id).length;
      const queued = `Approved proposal: ${runs} ${plural(runs, "run", "runs")} queued`;
      const notice = workerHold(workerTruth)
        ? queuedRunNotice(queued, workerTruth)
        : { text: `${queued} for the 6-check Gate`, tone: "ok" as const };
      showNotice(notice.text, notice.tone);
    } else if (resp.status === 409) {
      showNotice("Proposal or a ticket changed since review — refresh and re-inspect", "err");
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
    await refreshLiveState();
  };

  const handleDismissProposal = async (item: AttentionItem) => {
    if (!isLiveMode || !csrfToken || item.intake_id === undefined) return;
    const path = `/api/proposals/${item.intake_id}/dismiss`;
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, "", `Dismiss proposal for ${item.factory_id}`),
    });
    if (resp.ok) {
      showNotice(`Dismissed the proposed run for ${item.factory_id}`);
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
      headers: await mutatingHeaders(
        "POST",
        path,
        "",
        `Reject MCP write ${item.tool_name ?? approvalId}`
      ),
    });
    if (resp.ok) {
      showNotice(`Rejected MCP write ${approvalId}`);
      await refreshLiveState();
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
  };

  // #191: the hash is recomputed here over the exact text the card displayed, and the server
  // checks it against its own hash of the stored text. A hash from anywhere else is never used.
  const handleApproveCommand = async (item: AttentionItem, call: BlockedCall) => {
    const runId = item.run_id ?? item.id;
    if (!isLiveMode || !csrfToken) return;
    const shown = await sha256Hex(call.command);
    if (!shown || shown !== call.command_sha256) {
      showNotice("This command changed since it was shown: refresh and re-inspect", "err");
      return;
    }
    const path = `/api/runs/${encodeURIComponent(runId)}/approvals/${call.request_id}/approve`;
    const rawBody = JSON.stringify({ expected_command_sha256: shown });
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, rawBody, `Approve a blocked call on ${runId}`),
      body: rawBody,
    });
    if (resp.ok) {
      showNotice(`Approved for the next attempt of ${runId} only`);
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
    await refreshLiveState();
  };

  const handleRejectCommand = async (item: AttentionItem, call: BlockedCall, note: string) => {
    const runId = item.run_id ?? item.id;
    if (!isLiveMode || !csrfToken) return;
    const path = `/api/runs/${encodeURIComponent(runId)}/approvals/${call.request_id}/reject`;
    const rawBody = JSON.stringify({ note });
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, rawBody, `Reject a blocked call on ${runId}`),
      body: rawBody,
    });
    if (resp.ok) {
      showNotice(`Rejected the blocked call on ${runId}`);
    } else {
      showNotice(await readErrorDetail(resp), "err");
    }
    await refreshLiveState();
  };

  const handleConfirmPreference = async (prefId: string) => {
    if (isLiveMode && csrfToken) {
      const path = `/api/preferences/${encodeURIComponent(prefId)}/activate`;
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, "", `Activate preference ${prefId}`),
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
        headers: await mutatingHeaders(
          "POST",
          path,
          "",
          `Promote preference ${prefId} to every factory (global)`
        ),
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
        headers: await mutatingHeaders("DELETE", path, "", `Remove preference ${prefId}`),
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
        headers: await mutatingHeaders(
          "POST",
          path,
          rawBody,
          `Suggest preference "${input.pref_key}" for ${input.factory_id}`
        ),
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
    async (sshCommand?: string): Promise<TerminalTab | void> => {
      if (isLiveMode && csrfToken) {
        const rawBody = JSON.stringify({ ssh_command: sshCommand ?? null });
        const resp = await fetch("/api/terminal/sessions", {
          method: "POST",
          headers: await mutatingHeaders(
            "POST",
            "/api/terminal/sessions",
            rawBody,
            sshCommand
              ? `Open browser terminal session for ${sshCommand}`
              : "Open browser terminal session"
          ),
          body: rawBody,
        });
        if (resp.ok) {
          const created = (await resp.json()) as TerminalTab;
          showNotice("Started PTY session");
          setTerminalTabs((prev) =>
            prev.some((t) => t.session_id === created.session_id) ? prev : [...prev, created]
          );
          void refreshTerminalSessions();
          return created;
        } else {
          showNotice(await readErrorDetail(resp), "err");
        }
      }
    },
    [isLiveMode, csrfToken, mutatingHeaders, refreshTerminalSessions, showNotice]
  );

  const handleSetupUg = useCallback(async () => {
    if (!isLiveMode || !csrfToken) return;
    setUgSettingUp(true);
    try {
      const path = "/api/terminal/ug/setup";
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders(
          "POST",
          path,
          "{}",
          "Set up Claude Code & Codex for Databricks system.ai"
        ),
        body: "{}",
      });
      if (resp.ok) {
        const next = (await resp.json()) as UgTerminalStatus;
        setUgStatus(next);
        if (next.phase === "ready") {
          showNotice("Coding agents ready — type claude or codex in a terminal tab.");
        }
      } else {
        // The bar shows the short, friendly error from the status endpoint (no stderr dump)
        try {
          const st = await fetchWithTimeout("/api/terminal/ug/status");
          if (st.ok) setUgStatus((await st.json()) as UgTerminalStatus);
        } catch {
          // Keep the previous status
        }
      }
    } finally {
      setUgSettingUp(false);
    }
  }, [isLiveMode, csrfToken, mutatingHeaders, showNotice]);

  const handleCloseTerminal = async (sessionId: string) => {
    if (!isLiveMode || !csrfToken) return;
    setTerminalTabs((prev) => prev.filter((t) => t.session_id !== sessionId));
    const path = `/api/terminal/sessions/${encodeURIComponent(sessionId)}`;
    const resp = await fetch(path, {
      method: "DELETE",
      headers: await mutatingHeaders("DELETE", path, "", `Close browser terminal ${sessionId}`),
    });
    if (resp.ok) {
      showNotice(`Closed terminal ${sessionId}`);
    } else if (resp.status !== 404) {
      showNotice(await readErrorDetail(resp), "err");
    }
    await refreshTerminalSessions();
  };

  const handleCancelGitHubFlow = useCallback(() => {
    if (ghPollTimerRef.current !== null) {
      window.clearTimeout(ghPollTimerRef.current);
      ghPollTimerRef.current = null;
    }
    setGithubDeviceFlow(null);
  }, []);

  const handleStartDeviceCode = async () => {
    if (isLiveMode && csrfToken) {
      const path = "/api/auth/device-code/start";
      const resp = await fetch(path, {
        method: "POST",
        headers: await mutatingHeaders("POST", path, "", "Start Databricks Device-Code login"),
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
    handleCancelGitHubFlow();
    const path = "/api/github/auth/start";
    const resp = await fetch(path, {
      method: "POST",
      headers: await mutatingHeaders("POST", path, "", "Start GitHub sign-in (device flow)"),
    });
    if (!resp.ok) {
      showNotice(await readErrorDetail(resp), "err");
      return;
    }
    const data = (await resp.json()) as {
      flow_id: string;
      user_code: string;
      verification_uri: string;
      interval?: number;
    };
    const baseInterval = Math.max(2, Number(data.interval ?? 5));
    setGithubDeviceFlow({
      flow_id: data.flow_id,
      user_code: data.user_code,
      verification_uri: data.verification_uri || "https://github.com/login/device",
      interval: baseInterval,
      polling: true,
      error: null,
    });

    const pollOnce = async (delaySec: number) => {
      try {
        const pollBody = JSON.stringify({ flow_id: data.flow_id });
        const pr = await fetch("/api/github/auth/poll", {
          method: "POST",
          headers: await mutatingHeaders(
            "POST",
            "/api/github/auth/poll",
            pollBody,
            "Check GitHub sign-in status"
          ),
          body: pollBody,
        });
        if (!pr.ok) {
          const detail = await readErrorDetail(pr);
          setGithubDeviceFlow((prev) =>
            prev && prev.flow_id === data.flow_id ? { ...prev, polling: false, error: detail } : prev
          );
          return;
        }
        const pData = (await pr.json()) as { status?: string; error?: string; login?: string };
        if (pData.status === "authenticated") {
          setGithubDeviceFlow(null);
          showNotice(`Signed in to GitHub${pData.login ? ` as ${pData.login}` : ""}`);
          await refreshLiveState();
          return;
        }
        if (pData.status === "pending") {
          const nextDelay = pData.error === "slow_down" ? delaySec + 5 : delaySec;
          ghPollTimerRef.current = window.setTimeout(() => {
            void pollOnce(nextDelay);
          }, nextDelay * 1000);
          return;
        }
        setGithubDeviceFlow((prev) =>
          prev && prev.flow_id === data.flow_id
            ? { ...prev, polling: false, error: pData.error ?? "GitHub authorization did not complete." }
            : prev
        );
      } catch (err) {
        setGithubDeviceFlow((prev) =>
          prev && prev.flow_id === data.flow_id
            ? {
                ...prev,
                polling: false,
                error: err instanceof Error ? err.message : "Polling failed",
              }
            : prev
        );
      }
    };

    ghPollTimerRef.current = window.setTimeout(() => {
      void pollOnce(baseInterval);
    }, baseInterval * 1000);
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
      headers: await mutatingHeaders("DELETE", path, "", `Remove passkey ${credId.slice(0, 8)}…`),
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

  const handleNewThread = useCallback(() => {
    // A running turn keeps streaming into its own conversation; only the screen changes
    detailReqRef.current += 1;
    showThread(null, []);
    setTurnError(null);
  }, [showThread]);

  const handleSubmitPrompt = async (overridePrompt?: string, overrideMode?: PromptMode) => {
    const cleanPrompt = (overridePrompt ?? prompt).trim();
    const activeMode = overrideMode ?? mode;
    if (!cleanPrompt) return;
    setTurnError(null);

    if (isLiveMode) {
      if (!csrfToken) {
        setTurnError("Session not ready yet. Retry loading PartyFact before submitting a turn.");
        return;
      }
      // One turn at a time: its stream may still be finishing in a thread the user left
      if (liveTurnRef.current) {
        showNotice("Wait for the running turn to finish before sending another", "err");
        return;
      }
      // A live turn supersedes the one-time reload restore. Otherwise the first turn of a
      // fresh session (conversation_id arrives while turns are still empty) triggers the
      // restore effect, whose late GET of the not-yet-persisted conversation wipes the turn.
      // A restore already in flight still lands: it merges this turn's live card.
      restoredConvRef.current = true;
      const sentFrom = shownRef.current;
      const token = ++turnTokenRef.current;
      setLiveTurn({
        token,
        conversationId: sentFrom.conversationId,
        view: sentFrom.view,
        mode: activeMode,
        prompt: cleanPrompt,
        surfaceId: null,
        lastEnvelope: null,
      });
      setPrompt("");
      // Every handler below is bound to this turn and does nothing once it has finished
      const current = () => (liveTurnRef.current?.token === token ? liveTurnRef.current : null);
      const patchTurn = (patch: Partial<LiveTurn>) => {
        const cur = current();
        if (cur) setLiveTurn({ ...cur, ...patch });
      };
      const onScreen = () => {
        const cur = current();
        return cur !== null && isTurnOnScreen(cur, shownRef.current);
      };
      // The server names a fresh thread's conversation; it is adopted only if still on screen
      const bindConversation = (convId: string) => {
        const cur = current();
        if (!cur || cur.conversationId) return;
        const adopt = isTurnOnScreen(cur, shownRef.current);
        setLiveTurn({ ...cur, conversationId: convId });
        if (adopt) setShown({ ...shownRef.current, conversationId: convId });
      };
      const reportError = (message: string) => {
        if (onScreen()) setTurnError(message);
        else showNotice(message, "err");
      };
      try {
        const rawBody = JSON.stringify({
          mode: activeMode,
          prompt: cleanPrompt,
          factory_id: selectedFactoryId || factories[0]?.factory_id || null,
          conversation_id: sentFrom.conversationId,
        });
        const resp = await fetch("/api/a2ui/turn", {
          method: "POST",
          headers: await mutatingHeaders(
            "POST",
            "/api/a2ui/turn",
            rawBody,
            `Send ${MODE_LABELS[activeMode]} message`
          ),
          body: rawBody,
        });
        if (!resp.ok) {
          reportError(await readErrorDetail(resp));
          return;
        }
        const data = (await resp.json()) as
          | A2UIEnvelope
          | { status: string; conversation_id?: string; surface_id: string; stream_url: string };

        if ("conversation_id" in data && typeof data.conversation_id === "string" && data.conversation_id) {
          bindConversation(data.conversation_id);
        }
        if ("surface_id" in data && typeof data.surface_id === "string" && data.surface_id) {
          patchTurn({ surfaceId: data.surface_id });
        }

        // Frames for a thread the user left only refresh the live copy, never the screen
        let listed = false;
        const appendEnvelope = (env: A2UIEnvelope) => {
          if (env.conversation_id) bindConversation(env.conversation_id);
          const visible = onScreen();
          patchTurn({ lastEnvelope: env });
          if (visible) {
            setTurns((prev) => upsertStreamedTurn(prev, env, activeMode, cleanPrompt));
          }
          // The conversation row exists by the first frame: list a new thread so the user can
          // switch away and back while it runs
          if (!listed) {
            listed = true;
            void refreshConversations();
          }
        };

        if (resp.status === 202 && "stream_url" in data && data.stream_url) {
          await new Promise<void>((resolve, reject) => {
            if (typeof EventSource === "undefined") {
              resolve();
              return;
            }
            activeTurnEsRef.current?.close();
            const es = new EventSource(data.stream_url);
            activeTurnEsRef.current = es;
            es.addEventListener("a2ui", (ev: MessageEvent) => {
              try {
                appendEnvelope(JSON.parse(String(ev.data)) as A2UIEnvelope);
              } catch {
                // ignore malformed frame
              }
            });
            es.addEventListener("end", () => {
              es.close();
              if (activeTurnEsRef.current === es) activeTurnEsRef.current = null;
              resolve();
            });
            es.onerror = () => {
              es.close();
              if (activeTurnEsRef.current === es) activeTurnEsRef.current = null;
              reject(new Error("A2UI live stream disconnected"));
            };
          });
        } else {
          appendEnvelope(data as A2UIEnvelope);
        }
        // Wherever the user is now, History picks up the finished turn
        void refreshConversations();
      } catch (err) {
        reportError(err instanceof Error ? err.message : "Network error submitting turn");
      } finally {
        const finished = current();
        if (finished) {
          recentTurnRef.current = finished;
          setLiveTurn(null);
        }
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
              props: { title: activeMode === "ask_genie" ? "Genie One" : "CoDAF Planner" },
              children: [{ id: "t1", component: "Text", props: { text: cleanPrompt } }],
            },
          ],
        },
      },
    };
    setTurns((prev) => [
      ...prev,
      { id: `${env.surface_id}-${nextSeq}`, mode: activeMode, prompt: cleanPrompt, envelope: env },
    ]);
    setPrompt("");
  };

  const handleA2UIAction = async (
    envelope: A2UIEnvelope,
    action: string,
    payload: Record<string, unknown>
  ) => {
    if (action === "open_factory_form") {
      setTab("factories");
      setFactoryFormOpen(true);
      requestFocus("factory-form");
      showNotice("Register a repository factory below to dispatch Databricks Sandboxes.");
      return;
    }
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
    if (action === "sync_factory_issues") {
      // Client-side only: the WebAuthn-guarded sync route, never the exempt /api/a2ui/event
      const factory =
        factories.find((f) => f.factory_id === payload.factory_id) ??
        factories.find((f) => f.factory_id === selectedFactoryId) ??
        factories[0];
      if (!factory) {
        showNotice("Register a repository factory before syncing issues", "err");
      } else if (syncBlockedReason) {
        showNotice(syncBlockedReason, "err");
      } else {
        setTab("attention");
        await handleSyncFactory(factory);
      }
      return;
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
      headers: await mutatingHeaders("POST", path, rawBody, `Run workspace action ${action}`),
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

  // Factory cards and the ⌘K palette give the same reason when GitHub sync is unavailable
  const syncBlockedReason = !githubConfigured
    ? "GitHub sign-in is not configured yet — see Settings to set it up"
    : !githubLogin
      ? "Connect GitHub in Settings to sync issues"
      : null;

  const paletteCommands = useMemo<PaletteCommand[]>(() => {
    // A fresh thread in the chosen mode, with the caret in the composer
    const startThread = (nextMode: PromptMode) => {
      setTab("workspace");
      handleNewThread();
      setMode(nextMode);
      requestFocus("composer");
    };
    const cmds: PaletteCommand[] = [
      { id: "nav-attention", group: "View", label: "Attention Queue", run: () => setTab("attention") },
      { id: "nav-workspace", group: "View", label: "Chat", run: () => setTab("workspace") },
      { id: "nav-factories", group: "View", label: "Factories & Runs", run: () => setTab("factories") },
      { id: "nav-terminal", group: "View", label: "Browser Terminal", run: () => setTab("terminal") },
      {
        id: "nav-preferences",
        group: "View",
        label: "Settings: Learned Preferences",
        run: () => openSettings("preferences"),
      },
      {
        id: "nav-setup",
        group: "View",
        label: "Settings: Setup & Auth",
        run: () => openSettings("connections"),
      },
      {
        id: "act-new-genie",
        group: "Action",
        label: "New Ask Genie thread",
        run: () => startThread("ask_genie"),
      },
      {
        id: "act-new-plan",
        group: "Action",
        label: "New Plan Coding thread",
        run: () => startThread("plan_coding"),
      },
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
        run: () => void runGuarded(handleTogglePause),
      },
      // #128: no dead "new tab" action when the app runs with the terminal off
      ...(terminalOff
        ? []
        : [
            {
              id: "act-term",
              group: "Action",
              label: "Open New Terminal Tab",
              run: () => {
                setTab("terminal");
                void runGuarded(async () => {
                  await handleCreateTerminal();
                });
              },
            },
          ]),
      {
        id: "act-refresh",
        group: "Action",
        label: "Refresh Live State",
        run: () => void refreshLiveState(),
      },
      {
        id: "act-live-event",
        group: "Action",
        // No "factory" in the label: typing it must still land on the first Factory entry
        label: liveEventCollapsed ? "Show Live Event" : "Hide Live Event",
        run: toggleLiveEvent,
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
    // After the Factory jumps, so typing a factory's name still lands on its jump first. A
    // blocked sync says what is missing in its row; run, it opens Settings with the card's reason.
    const blockedHint = !githubConfigured
      ? "GitHub not set up"
      : !githubLogin
        ? "Connect GitHub"
        : undefined;
    for (const f of factories) {
      const syncing = syncingFactoryId === f.factory_id;
      cmds.push({
        id: `sync-${f.factory_id}`,
        group: "Action",
        label: `Sync GitHub Issues: ${f.name || f.factory_id}`,
        hint: syncing ? "Syncing…" : blockedHint,
        run: () => {
          if (syncing) return;
          if (syncBlockedReason) {
            openSettings("connections");
            showNotice(syncBlockedReason, "err");
            return;
          }
          void runGuarded(() => handleSyncFactory(f));
        },
      });
    }
    // History is newest first
    for (const c of conversations.slice(0, 10)) {
      cmds.push({
        id: `thread-${c.conversation_id}`,
        group: "Thread",
        label: `Open thread: ${c.title || "Untitled session"}`,
        hint: c.mode === "plan_coding" ? MODE_LABELS.plan_coding : MODE_LABELS.ask_genie,
        run: () => {
          setTab("workspace");
          requestFocus("composer");
          void loadConversationDetail(c.conversation_id);
        },
      });
    }
    return cmds;
  }, [
    factories,
    conversations,
    paused,
    theme,
    liveEventCollapsed,
    sidebarCollapsed,
    syncingFactoryId,
    syncBlockedReason,
    githubConfigured,
    githubLogin,
    setTab,
    openSettings,
    showNotice,
    handleTogglePause,
    handleCreateTerminal,
    terminalOff,
    handleNewThread,
    handleSyncFactory,
    loadConversationDetail,
    refreshLiveState,
    requestFocus,
    runGuarded,
    toggleLiveEvent,
    toggleSidebar,
  ]);

  const authPillTone: "ok" | "neutral" | "warn" =
    authState === "RUNNING" || authState === "INTERACTIVE_OBO_ONLY"
      ? "ok"
      : authState === "LOADING"
        ? "neutral"
        : "warn";
  const authPillLabel =
    authState === "INTERACTIVE_OBO_ONLY" ? "Databricks: SSO" : `Auth: ${authState}`;
  // The pending turn and its spinner belong to the thread it was sent from
  const liveTurnOnScreen = liveTurn !== null && isTurnOnScreen(liveTurn, shown);
  const activeSurfaceStreaming = Boolean(
    liveTurn?.surfaceId && turns.some((t) => t.id === liveTurn.surfaceId)
  );
  // Badge buttons with "(Touch ID)" only when mutatingHeaders will really ask for a passkey
  const stepUpEnforced = webauthnActive && !devMode;
  const touchIdSuffix = stepUpEnforced ? " (Touch ID)" : "";
  // First run (zero factories) keeps the form open; it waits for the first load to decide
  const factoryFormShown =
    factoryFormOpen || (factories.length === 0 && loadState !== "loading");

  return (
    <div className={`codaf-shell ${sidebarCollapsed ? "is-rail-collapsed" : ""}`}>
      {mobileNavOpen && (
        <div
          className="codaf-mobile-scrim"
          aria-hidden="true"
          onClick={() => setMobileNavOpen(false)}
        />
      )}
      <aside className={`codaf-rail ${mobileNavOpen ? "is-mobile-open" : ""}`}>
        <div className="codaf-rail-top">
          <header className="codaf-brand">
            <div className="codaf-brand-row">
              <a className="codaf-brand-ident codaf-brand-home" href="#home" title="Home">
                <PartyFactMark className="codaf-mark" />
                <h1 className="codaf-rail-label">PartyFact</h1>
              </a>
              <button
                type="button"
                className="btn-icon codaf-rail-collapse-btn"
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
            </div>
            <p className="codaf-subtitle codaf-rail-label">Partner validation factory</p>
          </header>

          <nav className="codaf-nav" aria-label="Control Plane Views" ref={navRef}>
            <span className="codaf-nav-indicator" aria-hidden="true" ref={navPillRef} />
            <button
              type="button"
              title="Attention Queue"
              className={`codaf-nav-btn ${tab === "attention" ? "is-active" : ""}`}
              onClick={() => setTab("attention")}
            >
              <span className="codaf-nav-left">
                <InboxIcon size={15} />
                <span className="codaf-rail-label">Attention Queue</span>
              </span>
              <span className="codaf-nav-count codaf-rail-label" aria-hidden="true">
                {urgentAttentionCount}
              </span>
            </button>
            <button
              type="button"
              title="Chat"
              className={`codaf-nav-btn ${tab === "workspace" ? "is-active" : ""}`}
              onClick={() => setTab("workspace")}
            >
              <span className="codaf-nav-left">
                <SparkIcon size={15} />
                <span className="codaf-rail-label">Chat</span>
              </span>
            </button>
            <button
              type="button"
              title="Factories & Runs"
              className={`codaf-nav-btn ${tab === "factories" ? "is-active" : ""}`}
              onClick={() => setTab("factories")}
            >
              <span className="codaf-nav-left">
                <LayersIcon size={15} />
                <span className="codaf-rail-label">Factories &amp; Runs</span>
              </span>
              <span className="codaf-nav-count codaf-rail-label" aria-hidden="true">
                {factories.length}
              </span>
            </button>
            <button
              type="button"
              title="Skills"
              className={`codaf-nav-btn ${tab === "skills" ? "is-active" : ""}`}
              onClick={() => setTab("skills")}
            >
              <span className="codaf-nav-left">
                <BookIcon size={15} />
                <span className="codaf-rail-label">Skills</span>
              </span>
            </button>
            <button
              type="button"
              title="Browser Terminal"
              className={`codaf-nav-btn ${tab === "terminal" ? "is-active" : ""}`}
              onClick={() => setTab("terminal")}
            >
              <span className="codaf-nav-left">
                <TerminalIcon size={15} />
                <span className="codaf-rail-label">Browser Terminal</span>
              </span>
              {terminalTabs.length > 0 && (
                <span className="codaf-nav-count codaf-rail-label" aria-hidden="true">
                  {terminalTabs.length}
                </span>
              )}
            </button>
            <button
              type="button"
              title="Settings"
              className={`codaf-nav-btn ${tab === "settings" ? "is-active" : ""}`}
              onClick={() => openSettings(settingsSection)}
            >
              <span className="codaf-nav-left">
                <SlidersIcon size={15} />
                <span className="codaf-rail-label">Settings</span>
              </span>
              {preferences.length > 0 && (
                <span className="codaf-nav-count codaf-rail-label" aria-hidden="true">
                  {preferences.length}
                </span>
              )}
            </button>
          </nav>
        </div>

        <div className="codaf-rail-status" data-testid="status-bar">
          <div className="codaf-rail-status-details codaf-rail-label">
            <div className="codaf-status-row">
              <StatusPill tone={authPillTone} value={authState}>
                {authPillLabel}
              </StatusPill>
            </div>
            <div className="codaf-status-row">
              <span
                className="codaf-pill"
                title={githubLogin ?? (githubConfigured ? "Sign in required" : "Not configured")}
              >
                GitHub: {githubLogin ?? (githubConfigured ? "Sign in required" : "Not configured")}
              </span>
            </div>
            <div className="codaf-status-row">
              <StatusPill
                tone={workerPillState.tone}
                value={workerPillState.value}
                title={workerPillState.title}
              >
                Worker: {workerPillState.value}
              </StatusPill>
            </div>
          </div>
          <div className="codaf-rail-footer-actions">
            <button
              type="button"
              className="codaf-worker-toggle"
              title={paused ? "Resume Worker" : "Pause Worker"}
              onClick={() => void runGuarded(handleTogglePause)}
            >
              {paused ? <PlayIcon size={13} /> : <PauseIcon size={13} />}
              <span className="codaf-rail-label">{paused ? "Resume Worker" : "Pause Worker"}</span>
            </button>
            <ThemeToggle
              theme={theme}
              onToggle={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
            />
          </div>
        </div>
      </aside>

      <div className="codaf-main-col">
        <header className="codaf-topbar">
          <div className="codaf-topbar-left">
            <button
              type="button"
              className="btn-icon codaf-mobile-nav-btn"
              aria-label={mobileNavOpen ? "Close navigation menu" : "Open navigation menu"}
              aria-expanded={mobileNavOpen}
              data-testid="mobile-nav-toggle"
              onClick={() => setMobileNavOpen((open) => !open)}
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <line x1="2.5" y1="4" x2="13.5" y2="4" />
                <line x1="2.5" y1="8" x2="13.5" y2="8" />
                <line x1="2.5" y1="12" x2="13.5" y2="12" />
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
            {isLiveMode && <SecureCodeSignIn mutatingHeaders={mutatingHeaders} />}
            <button
              type="button"
              className="codaf-cmd-trigger"
              onClick={() => setPaletteOpen(true)}
            >
              <SearchIcon size={14} />
              <span>Command Palette</span>
              <kbd className="codaf-kbd">⌘K</kbd>
            </button>
            {isLiveMode && reconnecting && (
              <span
                className="codaf-pill codaf-reconnecting-pill"
                role="status"
                data-testid="reconnecting-chip"
                title="Live updates hit a network blip; retrying in the background"
              >
                <span className="codaf-dot" aria-hidden="true" />
                Reconnecting…
              </span>
            )}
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
              aria-label="Desktop notifications"
              aria-pressed={notificationsEnabled}
              title={
                notificationsEnabled
                  ? "Desktop notifications on: click to mute"
                  : "Get a desktop notification when a run needs you or the worker goes offline"
              }
              data-testid="notifications-toggle"
              onClick={() => void handleToggleNotifications()}
            >
              {notificationsEnabled ? <BellIcon size={15} /> : <BellOffIcon size={15} />}
            </button>
          </div>
        </header>

        <main className="codaf-workbench" ref={workbenchRef}>
          <LiveEventStrip
            runs={runs}
            factories={factories}
            collapsed={liveEventCollapsed}
            onToggleCollapsed={toggleLiveEvent}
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
              showTouchIdBadge={stepUpEnforced}
              onApproveTicket={(item) => void runGuarded(() => handleApproveTicket(item))}
              onReplyInput={(item, answer) => void runGuarded(() => handleReplyInput(item, answer))}
              onApproveMcp={(item) => void runGuarded(() => handleApproveMcp(item))}
              onRejectMcp={(item) => void runGuarded(() => handleRejectMcp(item))}
              onApproveProposal={(item) => void runGuarded(() => handleApproveProposal(item))}
              onDismissProposal={(item) => void runGuarded(() => handleDismissProposal(item))}
              onApproveCommand={(item, call) =>
                void runGuarded(() => handleApproveCommand(item, call))
              }
              onRejectCommand={(item, call, note) =>
                void runGuarded(() => handleRejectCommand(item, call, note))
              }
              onRetryRun={(runId) => void runGuarded(() => handleRetryRun(runId))}
              onOpenSetup={() => openSettings("connections")}
              onInspectRun={(runId) => {
                setTab("factories");
                setRunFocus((prev) => ({ runId, seq: (prev?.seq ?? 0) + 1 }));
                void runGuarded(() => handleStreamRun(runId));
              }}
            />
          )}

          {tab === "workspace" && (
            <div className="codaf-workspace-grid">
              <section className="codaf-section" aria-label="Chat">
                <div className="codaf-section-head">
                  <h2>Chat</h2>
                  <div className="codaf-workspace-controls">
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
                    </div>
                    <button
                      type="button"
                      data-testid="new-thread-btn"
                      disabled={turns.length === 0 && !liveTurnOnScreen}
                      title="Start a fresh thread (past threads stay saved in History)"
                      onClick={handleNewThread}
                    >
                      New Thread
                    </button>
                  </div>
                </div>

                {turnError && (
                  <div role="alert" className="codaf-alert is-error" data-testid="turn-error-banner">
                    <AlertIcon size={15} />
                    <span>{turnError}</span>
                  </div>
                )}

                {turns.length === 0 && !liveTurnOnScreen ? (
                  <div className="codaf-empty">
                    <strong>Start a conversation</strong>
                    <p>
                      Chat back-and-forth in <strong>Ask Genie (Non-Code)</strong> (direct Genie One
                      MCP with tables &amp; citations) or <strong>Plan Coding Task</strong>{" "}
                      (collaborative ticket planning on Claude Opus 5.5, executed in Databricks
                      Sandboxes).
                    </p>
                    <ChatStarterChips
                      mode={mode}
                      onSelectPrompt={(starter) => {
                        if (!submittingTurn) {
                          void runGuarded(() => handleSubmitPrompt(starter, mode));
                          return;
                        }
                        // Another thread's turn is still running: one turn at a time, so stage
                        // the starter in the composer for when it finishes
                        setPrompt(starter);
                        composerRef.current?.focus();
                      }}
                    />
                  </div>
                ) : (
                  <div className="codaf-thread">
                    {turns.map((t) => (
                      <div key={t.id} className="codaf-turn">
                        <div className="codaf-turn-prompt">
                          <span className="codaf-pill">{MODE_LABELS[t.mode]}</span>
                          <span>{promptLines(t.prompt)}</span>
                        </div>
                        <A2UISurface
                          envelope={t.envelope}
                          workspaceHost={workspaceHost}
                          onAction={(act, pay) =>
                            void runGuarded(() => handleA2UIAction(t.envelope, act, pay))
                          }
                        />
                      </div>
                    ))}
                    {liveTurn && liveTurnOnScreen && (
                      <div className="codaf-turn">
                        {!activeSurfaceStreaming && (
                          <div className="codaf-turn-prompt">
                            <span className="codaf-pill">{MODE_LABELS[liveTurn.mode]}</span>
                            <span>{promptLines(liveTurn.prompt)}</span>
                          </div>
                        )}
                        {!activeSurfaceStreaming && (
                          <div
                            className="codaf-turn-status"
                            aria-busy="true"
                            aria-label="Running orchestrator"
                          >
                            <span className="codaf-turn-dot" aria-hidden="true" />
                            <span>
                              {liveTurn.mode === "ask_genie"
                                ? `Genie One is searching workspace docs & data… (${turnElapsedSec}s)`
                                : `Claude Opus 5.5 is streaming & planning… (${turnElapsedSec}s)`}
                            </span>
                          </div>
                        )}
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
                  <textarea
                    ref={composerRef}
                    aria-label="Unified PartyFact Prompt"
                    rows={1}
                    value={prompt}
                    disabled={liveTurnOnScreen}
                    onChange={(e) => setPrompt(e.target.value)}
                    onKeyDown={(e) => {
                      // Enter sends and Shift+Enter is a newline; an IME's confirming Enter is
                      // neither (Safari reports it as keyCode 229 with isComposing already false)
                      if (e.key !== "Enter" || e.shiftKey) return;
                      if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                      e.preventDefault();
                      if (!submittingTurn) e.currentTarget.form?.requestSubmit();
                    }}
                    placeholder={
                      turns.length > 0
                        ? "Reply to refine or ask a follow-up..."
                        : mode === "ask_genie"
                          ? "Ask Genie One a read-only data or workspace question..."
                          : "Describe the feature or bug to plan & iterate on coding tickets..."
                    }
                  />
                  <button
                    type="submit"
                    className="btn-primary"
                    disabled={submittingTurn}
                    title={
                      submittingTurn && !liveTurnOnScreen
                        ? "A turn is still finishing in another thread"
                        : undefined
                    }
                  >
                    {liveTurnOnScreen ? "Working…" : "Submit"}
                  </button>
                </form>
              </section>

              <aside
                className="codaf-history-rail"
                aria-label="Session History"
                data-testid="history-rail"
              >
                <div className="codaf-history-head">
                  <strong>History</strong>
                  <span className="codaf-muted codaf-tabular">{conversations.length}</span>
                </div>
                {conversations.length === 0 ? (
                  <p className="codaf-muted">
                    Saved threads appear here automatically in Lakebase so you never lose context.
                  </p>
                ) : (
                  <ul className="codaf-history-list">
                    {conversations.map((c) => {
                      const active = c.conversation_id === conversationId;
                      const mLabel =
                        c.mode === "plan_coding" ? MODE_LABELS.plan_coding : MODE_LABELS.ask_genie;
                      return (
                        <li key={c.conversation_id}>
                          <button
                            type="button"
                            className={`codaf-history-item ${active ? "is-active" : ""}`}
                            title={c.title || "Untitled session"}
                            aria-current={active ? "true" : undefined}
                            onClick={() => void loadConversationDetail(c.conversation_id)}
                          >
                            <span className="codaf-history-title">
                              {c.title || "Untitled session"}
                            </span>
                            <span className="codaf-history-meta">{mLabel}</span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </aside>
            </div>
          )}

          {tab === "factories" && (
            <section className="codaf-section" aria-label="Factories and Live Runs">
              <div className="codaf-section-head">
                <h2>
                  Factories ({factories.length}) &amp; Live Runs ({runs.length})
                </h2>
                {factories.length > 0 && (
                  <button
                    type="button"
                    className="codaf-register-toggle"
                    aria-expanded={factoryFormOpen}
                    aria-controls="register-factory-form"
                    onClick={() => setFactoryFormOpen((open) => !open)}
                  >
                    + Register a factory
                  </button>
                )}
              </div>

              {factoryFormShown && (
                <form
                  id="register-factory-form"
                  className="codaf-item codaf-form-grid"
                  data-testid="create-factory-form"
                  onSubmit={(e) => void runGuarded(() => handleCreateFactory(e))}
                >
                  <strong>Register a factory</strong>
                  <div className="codaf-input-row">
                    <input
                      ref={factoryIdInputRef}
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
                      Create Factory{touchIdSuffix}
                    </button>
                  </div>
                </form>
              )}

              <RunsPanel
                runs={runs}
                factories={factories}
                workspaceHost={workspaceHost}
                transcript={runTranscript}
                focusRequest={runFocus}
                actionSuffix={touchIdSuffix}
                onViewTranscript={(runId) => void runGuarded(() => handleStreamRun(runId))}
                onHideTranscript={handleHideTranscript}
                onCancelRun={(runId) => void runGuarded(() => handleCancelRun(runId))}
                onRetryRun={(runId) => void runGuarded(() => handleRetryRun(runId))}
                onOpenSsh={(sshCommand) => {
                  setTab("terminal");
                  if (terminalOff) return; // the terminal view explains why (#128)
                  void runGuarded(async () => {
                    await handleCreateTerminal(sshCommand);
                  });
                }}
              />

              {factories.length > 0 && (
                <div className="codaf-group" data-testid="factories-panel">
                  <h3 className="codaf-group-title">Factories</h3>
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
                      <div className="codaf-input-row">
                        <button
                          type="button"
                          disabled={syncBlockedReason !== null || syncingFactoryId === f.factory_id}
                          title={
                            syncBlockedReason ??
                            `Pull open issues from ${f.config.repo} into the Attention Queue`
                          }
                          onClick={() => void runGuarded(() => handleSyncFactory(f))}
                        >
                          <RefreshIcon size={14} />
                          <span>
                            {syncingFactoryId === f.factory_id
                              ? "Syncing…"
                              : `Sync GitHub Issues${touchIdSuffix}`}
                          </span>
                        </button>
                        {syncBlockedReason && (
                          <>
                            <span className="codaf-muted">{syncBlockedReason}</span>
                            <button
                              type="button"
                              className="btn-xs"
                              onClick={() => openSettings("connections")}
                            >
                              Open Settings
                            </button>
                          </>
                        )}
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </section>
          )}

          {tab === "skills" && <SkillsView api={skillsApi} />}

          {tab === "terminal" && (
            <TerminalView
              initialTabs={terminalTabs}
              maxSessions={terminalMaxSessions}
              liveWebSocket={isLiveMode}
              csrfToken={csrfToken}
              devMode={devMode}
              wsTicketRequired={wsTicketRequired}
              ugStatus={ugStatus}
              ugSettingUp={ugSettingUp}
              touchIdSuffix={touchIdSuffix}
              onSetupUg={() => void runGuarded(handleSetupUg)}
              onCreateSession={async (cmd) => {
                try {
                  return await handleCreateTerminal(cmd);
                } catch (err) {
                  if (err instanceof WebAuthnCancelledError) return undefined;
                  showNotice(err instanceof Error ? err.message : "Action failed", "err");
                  return undefined;
                }
              }}
              onCloseSession={(sid) => void runGuarded(() => handleCloseTerminal(sid))}
            />
          )}

          {tab === "settings" && (
            <section className="codaf-section" aria-label="Settings">
              <div className="codaf-section-head">
                <h2>Settings</h2>
                <div
                  role="tablist"
                  className="codaf-segmented"
                  aria-label="Settings Sections"
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected={settingsSection === "connections"}
                    aria-pressed={settingsSection === "connections"}
                    onClick={() => openSettings("connections")}
                  >
                    <ShieldIcon size={14} />
                    <span>Connections &amp; Auth</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={settingsSection === "preferences"}
                    aria-pressed={settingsSection === "preferences"}
                    onClick={() => openSettings("preferences")}
                  >
                    <SlidersIcon size={14} />
                    <span>Learned Preferences ({preferences.length})</span>
                  </button>
                </div>
              </div>

              {settingsSection === "connections" ? (
                <SetupPanel
                  setup={setupStatus}
                  omnigent={omnigentStatus}
                  devMode={devMode}
                  offlineOAuthEnabled={offlineOAuthEnabled}
                  githubConfigured={githubConfigured}
                  githubDeviceFlow={githubDeviceFlow}
                  requireWebAuthn={requireWebAuthn}
                  webauthnActive={webauthnActive}
                  factoryCount={factories.length}
                  passkeyCount={passkeyCount}
                  passkeyIds={passkeyIds}
                  onStartDeviceCode={() => void runGuarded(() => handleStartDeviceCode())}
                  onStartGitHubLogin={() => void runGuarded(() => handleStartGitHubLogin())}
                  onCancelGitHubFlow={handleCancelGitHubFlow}
                  onLogoutGitHub={() => void runGuarded(() => handleLogoutGitHub())}
                  onEnrollPasskey={(code) => void handleEnrollPasskey(code)}
                  onRevokePasskey={(id) => void runGuarded(() => handleRevokePasskey(id))}
                />
              ) : (
                <PreferencesPanel
                  preferences={preferences}
                  showTouchIdBadge={stepUpEnforced}
                  factoryIds={factories.map((f) => f.factory_id)}
                  onConfirm={(id) => void runGuarded(() => handleConfirmPreference(id))}
                  onPromoteGlobal={(id) => void runGuarded(() => handlePromotePreference(id))}
                  onDelete={
                    isLiveMode
                      ? (id) => void runGuarded(() => handleDeletePreference(id))
                      : undefined
                  }
                  onSuggest={
                    isLiveMode
                      ? (inp) => void runGuarded(() => handleSuggestPreference(inp))
                      : undefined
                  }
                />
              )}
            </section>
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
