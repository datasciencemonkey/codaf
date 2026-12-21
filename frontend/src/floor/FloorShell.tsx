import { useCallback, useEffect, useMemo, useState } from "react";
import { CommandPalette, type PaletteCommand } from "../components/CommandPalette";
import { CloseIcon } from "../components/Icons";
import { useAttentionTitle } from "../hooks/useAttentionTitle";
import { useThemeMode } from "../home/theme";
import { prefersReducedMotion } from "../motion/gsapMotion";
import { useAgentView } from "../state/useAgentView";
import { useApprovals } from "../state/useApprovals";
import { useConnectionFlows } from "../state/useConnectionFlows";
import { useConnectionsView } from "../state/useConnectionsView";
import { useRunsView } from "../state/useRunsView";
import { useLiveSync, useSession } from "../state/useSession";
import { AgentSheet } from "./AgentSheet";
import { ConnectionsPopover } from "./ConnectionsPopover";
import { connectionsSummary } from "./connectionsText";
import { RunRow } from "./FloorRows";
import { floorModel } from "./floorModel";
import { NeedsYou } from "./NeedsYou";
import { NextLine } from "./NextLine";
import { nextLine, type NextAction } from "./nextLine";
import { Overlay } from "./Overlay";
import { Section } from "./Section";
import { TopBar } from "./TopBar";
import { useFloorRoute } from "./useFloorRoute";
import "./floor.css";

/** Shipped is the history (spec §2.3): the newest few, then "Show all". */
const SHIPPED_PREVIEW = 5;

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
  const approvals = useApprovals(session);
  const connections = useConnectionsView(session);
  const flows = useConnectionFlows(session, connections);
  const agent = useAgentView(session);
  const { reconnecting } = useLiveSync(session, [connections.slice, approvals.slice, runs.slice, agent.slice]);
  const route = useFloorRoute();
  const { theme, toggleTheme } = useThemeMode();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [showAllShipped, setShowAllShipped] = useState(false);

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
  // A repo filter narrows the runs, never what needs the owner (§2.3, D1)
  const inRepo = <T extends { repo: string }>(list: T[]) =>
    route.repoFilter ? list.filter((r) => r.repo === route.repoFilter) : list;
  const working = inRepo(model.working);
  const shipped = inRepo(model.shipped);
  const stopped = inRepo(model.stopped);

  const now = Date.now();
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
    working: model.working.length,
    shipped: model.shippedTotal,
  });
  const allowedHosts = connections.view?.allowed_link_hosts ?? [];

  const { navigate } = route;
  const closeOverlay = useCallback(() => navigate({ overlay: null }), [navigate]);
  const paused = worker?.paused ?? false;
  const { guard } = session;
  const { setPaused } = agent;
  const togglePause = useCallback(() => void guard(() => setPaused(!paused)), [guard, setPaused, paused]);

  // "Review" brings Needs you to the top under the bar and puts focus on its first card
  const reviewNeedsYou = () => {
    const head = document.getElementById("floor-section-needs");
    if (!head) return;
    head.scrollIntoView?.({ block: "start", behavior: prefersReducedMotion() ? "auto" : "smooth" });
    const first = head.closest("section")?.querySelector<HTMLElement>(".fp-card");
    (first ?? head).focus({ preventScroll: true });
  };

  const act = (kind: NextAction) => {
    if (kind === "retry") void session.refreshAll();
    else if (kind === "resume") togglePause();
    else if (kind === "review") reviewNeedsYou();
    else {
      // "Connect" and "Sign in" do the thing: the code is on screen as the popover opens
      if (kind === "connect_github") flows.startGitHub();
      else flows.startDatabricks();
      navigate({ overlay: "connections" });
    }
  };

  const paletteCommands: PaletteCommand[] = [
    { id: "floor-connections", group: "Go to", label: "Connections", run: () => navigate({ overlay: "connections" }) },
    { id: "floor-agent", group: "Go to", label: "Agent settings", run: () => navigate({ overlay: "agent" }) },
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
    { id: "floor-workstation", group: "Go to", label: "Open the workstation", run: () => (window.location.hash = "#attention") },
  ];

  const visibleShipped = showAllShipped ? shipped : shipped.slice(0, SHIPPED_PREVIEW);

  return (
    <>
    <div className="fp-shell" data-testid="floor-shell">
      <TopBar
        connections={summary}
        devMode={connections.view?.dev_mode ?? false}
        theme={theme}
        onToggleTheme={toggleTheme}
        onOpenConnections={() => navigate({ overlay: "connections" })}
        onOpenPalette={() => setPaletteOpen(true)}
        onOpenAgent={() => navigate({ overlay: "agent" })}
      />

      <div className="fp-stage">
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

          {ready && (
            <>
              <NeedsYou
                approvals={approvals}
                stoppedRuns={model.stoppedAsks}
                now={now}
                allowedHosts={allowedHosts}
                onOpenRun={(runId) => navigate({ focusedRunId: runId })}
              />

              <Section id="working" label="Working" count={working.length}>
                {working.length === 0 ? (
                  <p className="fp-empty">Nothing is running.</p>
                ) : (
                  <ul className="fp-rows">
                    {working.map((r) => (
                      <RunRow key={r.run_id} run={r} now={now} allowedHosts={allowedHosts} />
                    ))}
                  </ul>
                )}
              </Section>

              <Section id="shipped" label="Shipped" count={route.repoFilter ? shipped.length : model.shippedTotal}>
                {shipped.length === 0 ? (
                  <p className="fp-empty">Pull requests land here.</p>
                ) : (
                  <>
                    <ul className="fp-rows">
                      {visibleShipped.map((r) => (
                        <RunRow key={r.run_id} run={r} now={now} allowedHosts={allowedHosts} />
                      ))}
                    </ul>
                    {shipped.length > SHIPPED_PREVIEW && (
                      <button
                        type="button"
                        className="fp-text-btn"
                        aria-expanded={showAllShipped}
                        onClick={() => setShowAllShipped((all) => !all)}
                      >
                        {showAllShipped ? "Show fewer" : `Show all ${shipped.length}`}
                      </button>
                    )}
                  </>
                )}
              </Section>

              {stopped.length > 0 && (
                <details className="fp-stopped">
                  <summary className="fp-stopped-head">
                    <svg className="fp-chevron" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
                      <path d="M3.5 2.5 6 5 3.5 7.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
                    </svg>
                    <span className="fp-label">Stopped</span>
                    <span className="fp-count">{stopped.length}</span>
                  </summary>
                  <ul className="fp-rows">
                    {stopped.map((r) => (
                      <RunRow key={r.run_id} run={r} now={now} allowedHosts={allowedHosts} />
                    ))}
                  </ul>
                </details>
              )}
            </>
          )}
        </main>
      </div>

      <Overlay open={route.overlay === "connections"} kind="popover" title="Connections" onClose={closeOverlay}>
        <ConnectionsPopover connections={connections} flows={flows} now={new Date(now)} />
      </Overlay>
      <Overlay open={route.overlay === "agent"} kind="sheet" title="Agent" onClose={closeOverlay}>
        <AgentSheet view={agent.view} onTogglePause={togglePause} />
      </Overlay>
    </div>
    {/* Outside the shell: the palette keeps the workstation's own button styles */}
    <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} commands={paletteCommands} />
    </>
  );
}
