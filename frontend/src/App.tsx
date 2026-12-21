import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { A2UISurface, type A2UIEnvelope } from "./a2ui/A2UISurface";
import { SecureCodeSignIn } from "./auth/SecureCodeSignIn";
import { AttentionQueue, type AttentionItem } from "./components/AttentionQueue";
import { ChatStarterChips } from "./components/ChatStarterChips";
import { CommandPalette, type PaletteCommand } from "./components/CommandPalette";
import { LiveEventStrip } from "./components/LiveEventStrip";
import { NoticeBanner } from "./components/NoticeBanner";
import { PartyFactMark } from "./components/PartyFactMark";
import { RunsPanel, type RunFocusRequest } from "./components/RunsPanel";
import { StatusPill } from "./components/StatusPill";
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
import { PreferencesPanel, type PreferenceItem } from "./components/PreferencesPanel";
import { SetupPanel } from "./components/SetupPanel";
import type { PromptMode } from "./api/types";
import {
  notificationToggleNotice,
  useAttentionNotifications,
  useNotificationPreference,
} from "./hooks/useAttentionNotifications";
import { useAttentionTitle } from "./hooks/useAttentionTitle";
import { loadGsap } from "./motion/gsapMotion";
import { useNavIndicator, useViewReveal } from "./motion/useMotion";
import { SkillsView } from "./skills/SkillsView";
import { useAgentConversation } from "./state/useAgentConversation";
import { useAttention } from "./state/useAttention";
import { useConnections } from "./state/useConnections";
import { usePreferences } from "./state/usePreferences";
import { useRuns } from "./state/useRuns";
import { useLiveSync, useSession } from "./state/useSession";
import { useSkillsApi } from "./state/useSkills";
import { useTerminal } from "./state/useTerminal";
import { workerPill } from "./state/workerTruth";
import { TerminalView } from "./terminal/TerminalView";

// Pure helpers moved to the state hooks (#201); re-exported for the tests that pin them
export { isTurnOnScreen, upsertStreamedTurn } from "./state/useAgentConversation";

type TabId = "attention" | "workspace" | "factories" | "skills" | "terminal" | "settings";
type SettingsSection = "connections" | "preferences";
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

/**
 * The workstation (the old UI, frozen until the Floorplan flip in S9). Its data lives in the
 * `state/` hooks the Floor shares (#201); this component owns only its own screen state.
 */
export function App({
  initialAttention,
  initialPreferences,
  authState: initialAuthState,
  githubLogin: initialGithubLogin = null,
  workspaceHost: initialWorkspaceHost = "localhost",
}: AppProps) {
  const isLiveMode = initialAttention === undefined && initialPreferences === undefined;
  const session = useSession({ live: isLiveMode, workspaceHost: initialWorkspaceHost });
  const { devMode, workspaceHost, loadState, loadError, refreshing, mutatingHeaders } = session;
  const runGuarded = session.guard;
  const showNotice = session.notify;
  const refreshLiveState = session.refreshAll;

  const runsState = useRuns(session);
  const { runs, factories, worker, selectedFactoryId } = runsState;
  const paused = worker.paused;
  const workerPillState = workerPill(worker);
  const attention = useAttention(session, {
    worker,
    onWorkerPaused: runsState.setPaused,
    initial: initialAttention,
  });
  const connections = useConnections(session, { initialAuthState, initialGithubLogin });
  const { authState, githubLogin, githubConfigured } = connections;
  const syncBlockedReason = connections.githubBlockedReason;
  const prefs = usePreferences(session, initialPreferences);
  const preferences = prefs.preferences;
  const terminal = useTerminal(session);
  const terminalOff = terminal.off;
  const conversation = useAgentConversation(session, {
    factoryId: selectedFactoryId || factories[0]?.factory_id || null,
    acceptLaunchHandoff: isLiveMode,
  });
  const {
    mode,
    setMode,
    prompt,
    setPrompt,
    turns,
    conversations,
    conversationId,
    liveTurn,
    liveTurnOnScreen,
    activeSurfaceStreaming,
    turnElapsedSec,
    turnError,
  } = conversation;
  const submittingTurn = conversation.submitting;
  const skillsApi = useSkillsApi(session);

  const { enabled: notificationsEnabled, toggle: toggleNotifications } =
    useNotificationPreference();
  // Slice order is commit order: the worker status (runs) overrides the attention list's flag
  const { reconnecting } = useLiveSync(
    session,
    [connections.slice, attention.slice, runsState.slice, prefs.slice, terminal.slice, conversation.slice],
    // Opted-in pings need fresh attention while the owner is in another tab
    { pollWhileHidden: notificationsEnabled }
  );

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

  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  useEffect(() => fitComposer(composerRef.current), [prompt, tab]);

  const [newFacId, setNewFacId] = useState("");
  const [newFacName, setNewFacName] = useState("");
  const [newFacRepo, setNewFacRepo] = useState("");
  const [newFacIntent, setNewFacIntent] = useState("");
  const [newFacTarget, setNewFacTarget] = useState<"sandbox" | "in_app">("sandbox");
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

  const navRef = useRef<HTMLElement | null>(null);
  const navPillRef = useRef<HTMLSpanElement | null>(null);
  const workbenchRef = useRef<HTMLElement | null>(null);
  const topbarTitleRef = useRef<HTMLElement | null>(null);

  // Motion: GSAP arrives as a lazy chunk after first paint, so the first view never animates
  useEffect(() => {
    void loadGsap();
  }, []);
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
    };
  }, []);

  const urgentAttentionCount = attention.urgentCount;
  useAttentionTitle(urgentAttentionCount);
  const focusAttention = useCallback(() => setTab("attention"), [setTab]);
  useAttentionNotifications({
    items: attention.items,
    enabled: notificationsEnabled,
    onFocusAttention: focusAttention,
    ready: loadState === "ready",
  });
  const handleToggleNotifications = useCallback(async () => {
    const notice = notificationToggleNotice(await toggleNotifications());
    showNotice(notice.text, notice.tone);
  }, [toggleNotifications, showNotice]);

  const handleTogglePause = runsState.togglePause;
  const handleSyncFactory = runsState.syncFactory;
  const handleCreateTerminal = terminal.createSession;
  const handleNewThread = conversation.newThread;
  const loadConversationDetail = conversation.openThread;

  const handleCreateFactory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newFacId.trim() || !newFacName.trim() || !newFacRepo.trim() || !newFacIntent.trim()) {
      return;
    }
    const created = await runsState.createFactory({
      factory_id: newFacId,
      name: newFacName,
      repo: newFacRepo,
      intent: newFacIntent,
      execution_target: newFacTarget,
    });
    if (!created) return;
    setFactoryFormOpen(false);
    setNewFacId("");
    setNewFacName("");
    setNewFacRepo("");
    setNewFacIntent("");
    await refreshLiveState();
  };

  // Inspect Stream (#101): the run card RunsPanel scrolls into view and focuses (bump seq to repeat)
  const [runFocus, setRunFocus] = useState<RunFocusRequest | null>(null);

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
      await conversation.submit(payload.prompt, targetMode);
      return;
    }
    if (action === "draft_ticket_preview" && Object.keys(payload).length > 0) {
      const summary = Object.entries(payload)
        .filter(([, v]) => v !== "" && v !== undefined && v !== null)
        .map(([k, v]) => `${k}: ${String(v)}`)
        .join(", ");
      if (summary) {
        setMode("plan_coding");
        await conversation.submit(`Proceed with these scoping choices: ${summary}`, "plan_coding");
        return;
      }
    }
    if (action === "sync_factory_issues") {
      // Client-side only: the sync route, never /api/a2ui/event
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
    await conversation.sendSurfaceEvent(envelope, action, payload);
  };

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
          runsState.selectFactory(f.factory_id);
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
      const syncing = runsState.syncingFactoryId === f.factory_id;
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
    runsState.syncingFactoryId,
    runsState.selectFactory,
    syncBlockedReason,
    githubConfigured,
    githubLogin,
    setTab,
    setMode,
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
              {terminal.tabs.length > 0 && (
                <span className="codaf-nav-count codaf-rail-label" aria-hidden="true">
                  {terminal.tabs.length}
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
                title="CODAF_DEV_MODE=true: local owner, no JWKS check"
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

          {session.notice && (
            <NoticeBanner
              tone={session.notice.tone}
              text={session.notice.text}
              onDismiss={session.dismissNotice}
            />
          )}

          {tab === "attention" && (
            <AttentionQueue
              items={attention.items}
              workspaceHost={workspaceHost}
              loading={loadState === "loading"}
              onApproveTicket={(item) => void runGuarded(() => attention.approveTicket(item))}
              onReplyInput={(item, answer) => void runGuarded(() => attention.answer(item, answer))}
              onApproveMcp={(item) => void runGuarded(() => attention.approveMcpWrite(item))}
              onRejectMcp={(item) => void runGuarded(() => attention.rejectMcpWrite(item))}
              onApproveProposal={(item) => void runGuarded(() => attention.approveProposal(item))}
              onDismissProposal={(item) => void runGuarded(() => attention.dismissProposal(item))}
              onApproveCommand={(item, call) =>
                void runGuarded(() => attention.approveCommand(item, call))
              }
              onRejectCommand={(item, call, note) =>
                void runGuarded(() => attention.rejectCommand(item, call, note))
              }
              onRetryRun={(runId) => void runGuarded(() => runsState.retry(runId))}
              onOpenSetup={() => openSettings("connections")}
              onInspectRun={(runId) => {
                setTab("factories");
                setRunFocus((prev) => ({ runId, seq: (prev?.seq ?? 0) + 1 }));
                void runGuarded(() => runsState.streamRun(runId));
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
                          void runGuarded(() => conversation.submit(starter, mode));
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
                    void conversation.submit();
                  }}
                >
                  {factories.length > 0 && (
                    <select
                      aria-label="Target Factory"
                      className="codaf-select-inline"
                      value={selectedFactoryId || factories[0].factory_id}
                      onChange={(e) => runsState.selectFactory(e.target.value)}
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
                      Create Factory
                    </button>
                  </div>
                </form>
              )}

              <RunsPanel
                runs={runs}
                factories={factories}
                workspaceHost={workspaceHost}
                transcript={runsState.transcript}
                focusRequest={runFocus}
                onViewTranscript={(runId) => void runGuarded(() => runsState.streamRun(runId))}
                onHideTranscript={runsState.hideTranscript}
                onCancelRun={(runId) => void runGuarded(() => runsState.cancel(runId))}
                onRetryRun={(runId) => void runGuarded(() => runsState.retry(runId))}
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
                          disabled={syncBlockedReason !== null || runsState.syncingFactoryId === f.factory_id}
                          title={
                            syncBlockedReason ??
                            `Pull open issues from ${f.config.repo} into the Attention Queue`
                          }
                          onClick={() => void runGuarded(() => handleSyncFactory(f))}
                        >
                          <RefreshIcon size={14} />
                          <span>
                            {runsState.syncingFactoryId === f.factory_id
                              ? "Syncing…"
                              : "Sync GitHub Issues"}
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
              initialTabs={terminal.tabs}
              maxSessions={terminal.maxSessions}
              liveWebSocket={isLiveMode}
              ugStatus={terminal.ugStatus}
              ugSettingUp={terminal.ugSettingUp}
              onSetupUg={() => void runGuarded(terminal.setupUg)}
              onCreateSession={async (cmd) => {
                try {
                  return await handleCreateTerminal(cmd);
                } catch (err) {
                  showNotice(err instanceof Error ? err.message : "Action failed", "err");
                  return undefined;
                }
              }}
              onCloseSession={(sid) => void runGuarded(() => terminal.closeSession(sid))}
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
                  setup={connections.setupStatus}
                  omnigent={connections.omnigentStatus}
                  devMode={devMode}
                  githubConfigured={githubConfigured}
                  githubDeviceFlow={connections.githubFlow}
                  factoryCount={factories.length}
                  onStartGitHubLogin={() => void runGuarded(() => connections.startGitHubLogin())}
                  onCancelGitHubFlow={connections.cancelGitHubLogin}
                  onLogoutGitHub={() => void runGuarded(() => connections.logoutGitHub())}
                />
              ) : (
                <PreferencesPanel
                  preferences={preferences}
                  factoryIds={factories.map((f) => f.factory_id)}
                  onConfirm={(id) => void runGuarded(() => prefs.activate(id))}
                  onPromoteGlobal={(id) => void runGuarded(() => prefs.promote(id))}
                  onDelete={
                    isLiveMode
                      ? (id) => void runGuarded(() => prefs.remove(id))
                      : undefined
                  }
                  onSuggest={
                    isLiveMode
                      ? (inp) => void runGuarded(() => prefs.suggest(inp))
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
    </div>
  );
}
