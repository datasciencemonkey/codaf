import { useCallback, useEffect, useLayoutEffect, useMemo, useRef } from "react";
import { CloseIcon } from "../components/Icons";
import { useAttentionNotifications, useNotificationPreference } from "../hooks/useAttentionNotifications";
import { useAttentionTitle } from "../hooks/useAttentionTitle";
import { prefersReducedMotion } from "../motion/gsapMotion";
import { useApprovals } from "../state/useApprovals";
import { useConnectionFlows } from "../state/useConnectionFlows";
import { useConnectionsView } from "../state/useConnectionsView";
import { useFloorStatsView } from "../state/useFloorStatsView";
import { useRunsView } from "../state/useRunsView";
import { useLivePoll } from "../state/useSession";
import { TurnApproval } from "./TurnApproval";
import { agentSheetSections } from "./AgentSheetSections";
import { ArchivePage } from "./ArchivePage";
import { ConnectionsPopover } from "./ConnectionsPopover";
import { connectionsSummary } from "./connectionsText";
import { cardAnchorId } from "./approvalText";
import type { DeveloperPart, DeveloperViewProps } from "./developerPart";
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
import { StatusChart } from "./StatusChart";
import { statusChart } from "./statusChartModel";
import { useFirstRun } from "./useFirstRun";
import { Floor } from "./Floor";

const secondsSince = (iso: string | null | undefined, now: number) =>
  iso ? Math.max(0, Math.floor((now - Date.parse(iso)) / 1000)) : null;

/**
 * The developer screens (#394): Home, the Floor (Floorplan spec §2, #201: the Next line and the run
 * sections on one fixed 720 px column over a dot grid), the Archive, Connections and Guardrails,
 * with all the state they need. A chunk of its own (`editions.ts`), mounted the first time the
 * developer view is chosen and kept from then on, so a switch keeps its place.
 *
 * It reads only the contract's views (`state/use*View`, `useApprovals`), and draws nothing here: it
 * hands the shell a `DeveloperPart`, and the shell's pieces draw that in their own places.
 */
export function DeveloperView({ session, agent, route, onScreen, onAskAgent, store }: DeveloperViewProps): null {
  const runs = useRunsView(session);
  const stats = useFloorStatsView(session);
  const approvals = useApprovals(session);
  const connections = useConnectionsView(session);
  const flows = useConnectionFlows(session, connections, { paused: !onScreen });
  // The first-run tutorial (S6): it reads the conversation only until it is over
  const firstRun = useFirstRun(session, {
    runs: runs.view,
    runsFailed: runs.error !== null,
    pending: approvals.pending,
    connections: connections.view,
    paused: !onScreen,
  });
  const own = [connections.slice, approvals.slice, runs.slice, stats.slice];
  const slices = [...own, ...firstRun.slices];
  // The session's first refresh was over before this view existed: its own first read, in one go
  const first = useRef(own);
  useEffect(() => {
    void Promise.all(first.current.map((slice) => slice.load())).then((commits) => commits.forEach((commit) => commit()));
  }, []);
  // Desktop notifications (spec §2.10, #260): a backgrounded tab keeps polling while they are on
  const notifications = useNotificationPreference();
  const { reconnecting } = useLivePoll(session, { pollWhileHidden: notifications.enabled, timed: onScreen });

  const model = useMemo(() => floorModel(runs.view, approvals.pending), [runs.view, approvals.pending]);
  useAttentionTitle(onScreen ? model.waiting.length : 0);
  const now = Date.now();
  // The status chart (#320). The clock only names the days while the stats are unread, so it
  // is not a dependency: the chart is redrawn when a list or the stats change, not every tick
  // Needs you: every card and stopped ask, and every bay held with no card (a sign-in, GitHub)
  const chart = useMemo(() => statusChart({ working: model.working.filter((r) => !idleChat(r)), needsYou: model.waiting.length + model.held.length, stats: stats.view, now }), [model, stats.view]);
  // Switched to before its first read (#378), the Floor is still checking
  const ready = session.loadState !== "loading" && (session.loadState === "error" || runs.view !== null || runs.error !== null);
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
    enabled: notifications.enabled && onScreen,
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

  const page = route.home ? (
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
      onAskAgent={onAskAgent}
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
  );

  const part: DeveloperPart = {
    slices,
    connections: summary,
    devMode: connections.view?.dev_mode ?? false,
    page,
    popover: (
      <Overlay open={onScreen && route.overlay === "connections"} kind="popover" title="Connections" onClose={closeOverlay}>
        <ConnectionsPopover connections={connections} flows={flows} now={new Date(now)} />
      </Overlay>
    ),
    sheet: (
      <Overlay
        open={onScreen && route.overlay === "guardrails"}
        kind="sheet"
        title="Guardrails"
        // Opened from a run's guardrail line: closing goes back to that run
        onClose={() => navigate({ overlay: null, focusedRunId: route.home ? null : (route.guardrailsRunId ?? null) })}
      >
        <GuardrailsSheet run={runs.view?.runs.find((r) => r.run_id === route.guardrailsRunId) ?? null} />
      </Overlay>
    ),
    stageHasComposer: firstRun.stage,
    mayHoldPanel: firstRun.holdsPanel,
    turns: {
      runs: runs.view?.runs ?? [],
      // The same `useApprovals` state as Needs you: deciding in either place resolves both
      renderApproval: (id, on) => (
        <TurnApproval
          id={id}
          approvals={approvals}
          allowedHosts={allowedHosts}
          onDecide={async (action) => {
            const result = await approvals.decide(action);
            on.decided();
            return result;
          }}
          onOpenRun={on.openRun}
        />
      ),
    },
    agentSheet: (sheet) => agentSheetSections(sheet, { notifications, onSignIn: () => act("sign_in") }),
    commands: (shared) => [
      route.home
        ? { id: "floor-floor", group: "Go to", label: "Open the Floor", run: () => navigate({ home: undefined }) }
        : { id: "floor-home", group: "Go to", label: "Home", run: () => navigate({ home: true }) },
      { id: "floor-connections", group: "Go to", label: "Connections", run: () => navigate({ overlay: "connections" }) },
      shared.agent,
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
      ...shared.view,
      shared.theme,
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
    ],
  };
  // After every render, before the browser paints: what the shell draws is never a render behind
  useLayoutEffect(() => store.set(part));
  useLayoutEffect(() => () => store.set(null), [store]);
  return null;
}
