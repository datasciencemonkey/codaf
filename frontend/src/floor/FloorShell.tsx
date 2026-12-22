import { useCallback, useEffect, useMemo, useState } from "react";
import { CommandPalette, type PaletteCommand } from "../components/CommandPalette";
import { CloseIcon } from "../components/Icons";
import { useAttentionNotifications, useNotificationPreference } from "../hooks/useAttentionNotifications";
import { useAttentionTitle } from "../hooks/useAttentionTitle";
import { useThemeMode } from "./theme";
import { prefersReducedMotion } from "../motion/gsapMotion";
import { useAgentView } from "../state/useAgentView";
import { useApprovals } from "../state/useApprovals";
import { useConnectionFlows } from "../state/useConnectionFlows";
import { useConnectionsView } from "../state/useConnectionsView";
import { useEarlierConversations } from "../state/useEarlierConversations";
import { useFloorStatsView } from "../state/useFloorStatsView";
import { useRunsView } from "../state/useRunsView";
import { useLiveSync, useSession } from "../state/useSession";
import { AgentPanel } from "./AgentPanel";
import { AgentSheet } from "./AgentSheet";
import { openAgentComposer } from "./agentHandoff";
import { ArchivePage } from "./ArchivePage";
import { ConnectionsPopover } from "./ConnectionsPopover";
import { connectionsSummary } from "./connectionsText";
import { cardAnchorId } from "./approvalText";
import { FirstRun } from "./FirstRun";
import { floorModel, idleChat } from "./floorModel";
import { useFloorNotices, type FloorNotice } from "./floorNotices";
import { floorHash } from "./floorRoute";
import { repoLabel } from "./runsModel";
import { GuardrailsSheet } from "./GuardrailsSheet";
import { Home } from "./Home";
import { homeCounts } from "./homeModel";
import { NeedsYou } from "./NeedsYou";
import { NextLine } from "./NextLine";
import { nextLine, type NextAction } from "./nextLine";
import { Overlay } from "./Overlay";
import { RestartNotice } from "./RestartNotice";
import { Section } from "./Section";
import { StatusChart } from "./StatusChart";
import { statusChart } from "./statusChartModel";
import { TopBar } from "./TopBar";
import { useFirstRun } from "./useFirstRun";
import { useFloorRoute } from "./useFloorRoute";
import "./floor.css";
// After floor.css: the runs surface's own sheet layers over the shell's
import { Floor } from "./Floor";

const secondsSince = (iso: string | null | undefined, now: number) =>
  iso ? Math.max(0, Math.floor((now - Date.parse(iso)) / 1000)) : null;

/**
 * The Floor (Floorplan spec §2, #201): the top bar, the Next line and the run sections on one
 * fixed 720 px column over a dot grid, with the agent dock's gutter kept free on wide screens.
 * It reads only the contract's views (`state/use*View`, `useApprovals`), on whatever
 * `ApiProvider` it is under; the session supplies the owner's CSRF token for writes.
 */
export function FloorShell() {
  const session = useSession({ live: true });
  const runs = useRunsView(session);
  const stats = useFloorStatsView(session);
  const approvals = useApprovals(session);
  const connections = useConnectionsView(session);
  const flows = useConnectionFlows(session, connections);
  const agent = useAgentView(session);
  // New conversation and Earlier conversations (#303): the panel's menu and the sheet share it
  const earlier = useEarlierConversations(session);
  // The first-run tutorial (S6): it reads the conversation only until it is over
  const firstRun = useFirstRun(session, {
    runs: runs.view,
    runsFailed: runs.error !== null,
    pending: approvals.pending,
    connections: connections.view,
  });
  // Desktop notifications (spec §2.10, #260): a backgrounded tab keeps polling while they are on
  const notifications = useNotificationPreference();
  const { reconnecting } = useLiveSync(
    session,
    [connections.slice, approvals.slice, runs.slice, stats.slice, agent.slice, ...firstRun.slices],
    { pollWhileHidden: notifications.enabled }
  );
  const route = useFloorRoute();
  const { theme, toggleTheme } = useThemeMode();
  const [paletteOpen, setPaletteOpen] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const model = useMemo(() => floorModel(runs.view, approvals.pending), [runs.view, approvals.pending]);
  useAttentionTitle(model.waiting.length);
  const now = Date.now();
  // The status chart (#320). The clock only names the days while the stats are unread, so it
  // is not a dependency: the chart is redrawn when a list or the stats change, not every tick
  // Needs you: every card and stopped ask, and every bay held with no card (a sign-in, GitHub)
  const chart = useMemo(() => statusChart({ working: model.working.filter((r) => !idleChat(r)), needsYou: model.waiting.length + model.held.length, stats: stats.view, now }), [model, stats.view]);
  const ready = session.loadState !== "loading";
  // A view that could not be read means the Floor cannot know: never "Nothing needed from you"
  const unreachable =
    session.loadState === "error" ||
    reconnecting ||
    [runs.error, approvals.error, connections.error, agent.error].some((e) => e !== null);
  const summary = connectionsSummary(connections.view, { unreachable });
  const worker = agent.view?.worker ?? null;
  const line = nextLine({
    loading: !ready,
    unreachable,
    background: connections.view?.databricks.background.state ?? null,
    github: connections.view?.github.state ?? null,
    waiting: model.waiting.length,
    paused: worker?.paused ?? false,
    queued: model.queued,
    workerOnline: worker?.online ?? null,
    lastSeenSeconds: secondsSince(worker?.last_seen_at, now),
    // An open chat waiting for the owner's next message is up, not working (#316)
    working: model.working.length - model.chatting,
    shipped: model.shippedTotal,
    firstRun: firstRun.step?.line ?? null,
    firstRunInline: firstRun.stage,
  });
  const allowedHosts = connections.view?.allowed_link_hosts ?? [];

  const { navigate } = route;
  const closeOverlay = useCallback(() => navigate({ overlay: null }), [navigate]);
  const paused = worker?.paused ?? false;
  const { guard } = session;
  const { setPaused } = agent;
  const togglePause = useCallback(() => void guard(() => setPaused(!paused)), [guard, setPaused, paused]);

  // "Review" brings Needs you to the top under the bar and puts focus on its first card (or on
  // the one a notification named, while it is still there)
  const reviewNeedsYou = (card?: string) => {
    const head = document.getElementById("floor-section-needs");
    if (!head) return;
    head.scrollIntoView?.({ block: "start", behavior: prefersReducedMotion() ? "auto" : "smooth" });
    const named = card ? document.getElementById(cardAnchorId(card)) : null;
    const first = named ?? head.closest("section")?.querySelector<HTMLElement>(".fp-card");
    (first ?? head).focus({ preventScroll: true });
  };

  const notices = useFloorNotices({ runs: runs.view?.runs, cards: model.cards, stoppedAsks: model.stoppedAsks });
  useAttentionNotifications({
    notices,
    enabled: notifications.enabled,
    ready: runs.view !== null && approvals.view !== null,
    onOpen: (n: FloorNotice) => {
      if ("run" in n.open) return navigate({ overlay: null, focusedRunId: n.open.run });
      const { card } = n.open;
      // Needs you is on the Floor: from Home or the Archive page, go there first
      navigate({ overlay: null, focusedRunId: null, archive: undefined, home: undefined });
      // After the closed overlay gives the Floor back
      window.setTimeout(() => reviewNeedsYou(card), 0);
    },
  });

  const act = (kind: NextAction) => {
    if (kind === "retry") void session.refreshAll();
    else if (kind === "resume") togglePause();
    else if (kind === "review") {
      // Needs you is on the Floor: from the Archive page, go there first
      if (route.archive) {
        navigate({ archive: undefined });
        window.setTimeout(() => reviewNeedsYou(), 0);
      } else reviewNeedsYou();
    }
    else {
      // "Connect" and "Sign in" do the thing: the code is on screen as the popover opens
      if (kind === "connect_github") flows.startGitHub();
      else flows.startDatabricks();
      navigate({ overlay: "connections" });
    }
  };

  // Home (#271): the brand links it; its second action opens the agent's composer, which is on
  // the Floor's first-run stage while the tutorial holds the panel
  const homeHref = floorHash({ ...route, home: true, focusedRunId: null, overlay: null, archive: undefined });
  const askAgent = () => {
    if (openAgentComposer()) return;
    navigate({ home: undefined });
    window.setTimeout(() => document.querySelector<HTMLElement>(".fp-beam-input")?.focus(), 0);
  };

  const paletteCommands: PaletteCommand[] = [
    route.home
      ? { id: "floor-floor", group: "Go to", label: "Open the Floor", run: () => navigate({ home: undefined }) }
      : { id: "floor-home", group: "Go to", label: "Home", run: () => navigate({ home: true }) },
    { id: "floor-connections", group: "Go to", label: "Connections", run: () => navigate({ overlay: "connections" }) },
    { id: "floor-agent", group: "Go to", label: "Agent settings", run: () => navigate({ overlay: "agent" }) },
    { id: "floor-archive", group: "Go to", label: "Archive", run: () => navigate({ archive: true }) },
    {
      id: "floor-guardrails",
      group: "Go to",
      label: "Guardrails",
      run: () => navigate({ overlay: "guardrails", guardrailsRunId: undefined }),
    },
    {
      id: "floor-group",
      group: "View",
      label: route.group === "repo" ? "Group by status" : "Group by repo",
      run: () => navigate({ group: route.group === "repo" ? "status" : "repo" }),
    },
    {
      id: "floor-theme",
      group: "View",
      label: `Switch to ${theme === "light" ? "dark" : "light"} theme`,
      run: toggleTheme,
    },
    {
      id: "floor-pause",
      group: "Action",
      label: paused ? "Resume new runs" : "Pause new runs",
      run: togglePause,
    },
    ...(runs.view?.repos ?? []).map((r) => ({
      id: `floor-repo-${r.repo}`,
      group: "View",
      label: `Show runs for ${repoLabel(r.repo)}`,
      run: () => navigate({ repoFilter: r.repo }),
    })),
  ];

  return (
    <>
    <div className="fp-shell" data-testid="floor-shell">
      <TopBar
        home={route.home === true}
        homeHref={homeHref}
        connections={summary}
        devMode={connections.view?.dev_mode ?? false}
        theme={theme}
        onToggleTheme={toggleTheme}
        onOpenConnections={() => navigate({ overlay: "connections" })}
        onOpenPalette={() => setPaletteOpen(true)}
        onOpenAgent={() => navigate({ overlay: "agent" })}
      />
      {/* #336: over every page and sheet once a write can't recover from a restart */}
      <RestartNotice />

      {/* One stage for both pages: the agent panel's dim and inert stay on it across a switch */}
      <div className={route.home ? "fp-stage fp-home" : "fp-stage"}>
        {route.home ? (
          <Home
            line={line}
            counts={homeCounts({
              checking: !ready || runs.view === null || approvals.view === null,
              unreadable: unreachable,
              model,
            })}
            connections={summary}
            notice={session.notice}
            floorHref={floorHash({ ...route, home: undefined, overlay: null })}
            walkthrough={firstRun.stage}
            onAction={act}
            onDismissNotice={session.dismissNotice}
            onOpenConnections={() => navigate({ overlay: "connections" })}
            onAskAgent={askAgent}
          />
        ) : (
        <main className="fp-floor" aria-label="Runs">
          <NextLine line={line} onAction={() => line.action && act(line.action.kind)} />

          {session.notice && (
            <p className="fp-toast" data-tone={session.notice.tone} role="status">
              <span>{session.notice.text}</span>
              <button type="button" className="fp-icon-btn" aria-label="Dismiss" onClick={session.dismissNotice}>
                <CloseIcon size={13} />
              </button>
            </p>
          )}

          {/* The Archive page (#266) stands in for the runs */}
          {ready && route.archive && (
            <ArchivePage
              session={session}
              now={now}
              allowedHosts={allowedHosts}
              archivedTotal={runs.view?.archived_total ?? null}
              onBack={() => {
                navigate({ archive: undefined });
                // Focus lands where the owner came from: the Archive link, else the first section
                window.setTimeout(() => document.querySelector<HTMLElement>(".fp-archive-link, .fp-section-head")?.focus(), 0);
              }}
            />
          )}

          {ready && !route.archive && firstRun.active && (
            <FirstRun
              state={firstRun}
              connections={connections}
              flows={flows}
              now={new Date(now)}
              sendIsNext={line.action === null}
              notReadyReason={agent.view && !agent.view.agent.ready ? (agent.view.agent.not_ready_reason ?? "The agent isn't ready yet.") : null}
              allowedHosts={allowedHosts}
              onOpenGuardrails={() => navigate({ overlay: "guardrails", guardrailsRunId: undefined })}
              onReview={() => reviewNeedsYou()}
            />
          )}

          {ready && !route.archive && (
            <>
              {/* The status chart (#320): once the Floor has runs, so never on the first-run stage */}
              {!firstRun.stage && runs.view !== null && runs.view.runs.length > 0 && (
                <StatusChart model={chart} unread={stats.view === null && stats.error !== null} />
              )}
              <NeedsYou
                approvals={approvals}
                stoppedRuns={model.stoppedAsks}
                now={now}
                allowedHosts={allowedHosts}
                onOpenRun={(runId) => navigate({ focusedRunId: runId })}
              />

              {/* The tutorial's stage is the empty Floor; the runs take shape on the first send */}
              {!firstRun.stage && (
                <Floor
                  session={session}
                  view={runs.view}
                  stats={stats.view}
                  repos={model.repos}
                  working={model.working}
                  shipped={model.shipped}
                  stopped={model.stopped}
                  earlier={model.earlier}
                  unreachable={unreachable}
                  onLift={act}
                  route={route}
                  now={now}
                  allowedHosts={allowedHosts}
                  github={connections.view?.github.state ?? null}
                  runsFailed={runs.error !== null}
                />
              )}
            </>
          )}
        </main>
        )}
      </div>

      <AgentPanel
        session={session}
        runs={runs.view?.runs ?? []}
        approvals={approvals}
        allowedHosts={allowedHosts}
        agent={agent.view?.agent ?? null}
        agentDock={route.agentDock}
        held={firstRun.holdsPanel}
        onFocusRun={(runId) => navigate({ focusedRunId: runId })}
        onOpenSettings={() => navigate({ overlay: "agent" })}
        earlier={earlier}
      />

      <Overlay open={route.overlay === "connections"} kind="popover" title="Connections" onClose={closeOverlay}>
        <ConnectionsPopover connections={connections} flows={flows} now={new Date(now)} />
      </Overlay>
      <Overlay open={route.overlay === "agent"} kind="sheet" title="Agent" onClose={closeOverlay}>
        <AgentSheet
          agent={agent}
          conversations={{
            earlier,
            runs: runs.view?.runs ?? [],
            approvals,
            allowedHosts,
            workspaceHost: session.workspaceHost,
            onFocusRun: (runId) => navigate({ overlay: null, focusedRunId: runId }),
          }}
          notifications={notifications}
          onSignIn={() => act("sign_in")}
        />
      </Overlay>
      <Overlay
        open={route.overlay === "guardrails"}
        kind="sheet"
        title="Guardrails"
        // Opened from a run's guardrail line: closing goes back to that run
        onClose={() => navigate({ overlay: null, focusedRunId: route.home ? null : (route.guardrailsRunId ?? null) })}
      >
        <GuardrailsSheet run={runs.view?.runs.find((r) => r.run_id === route.guardrailsRunId) ?? null} />
      </Overlay>
    </div>
    {/* Outside the shell: the palette keeps its own button styles (styles.css) */}
    <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} commands={paletteCommands} />
    </>
  );
}
