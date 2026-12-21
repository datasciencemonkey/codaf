import { useCallback, useEffect, useMemo, useState } from "react";
import { CommandPalette, type PaletteCommand } from "../components/CommandPalette";
import { CloseIcon } from "../components/Icons";
import { useAttentionTitle } from "../hooks/useAttentionTitle";
import { useThemeMode } from "../home/theme";
import { useAttention } from "../state/useAttention";
import { useConnections } from "../state/useConnections";
import { useRuns } from "../state/useRuns";
import { useLiveSync, useSession } from "../state/useSession";
import { useSkillsApi } from "../state/useSkills";
import { AgentSheet } from "./AgentSheet";
import { ConnectionsPopover } from "./ConnectionsPopover";
import { connectionsSummary } from "./connectionsText";
import { RunRow, WaitingRow } from "./FloorRows";
import { floorModel } from "./floorModel";
import { NextLine } from "./NextLine";
import { nextLine, type NextAction } from "./nextLine";
import { Overlay } from "./Overlay";
import { Section } from "./Section";
import { TopBar } from "./TopBar";
import { useFloorRoute } from "./useFloorRoute";
import "./floor.css";

/** Shipped is the history (spec §2.3): the newest few, then "Show all". */
const SHIPPED_PREVIEW = 5;

/**
 * The Floor (Floorplan spec §2, #201): the top bar, the Next line and the run sections on one
 * fixed 720 px column over a dot grid, with the agent dock's gutter kept free on wide screens.
 * It reads the API only through the `state/` hooks, on whatever `ApiProvider` it is under.
 */
export function FloorShell() {
  const session = useSession({ live: true });
  const runs = useRuns(session);
  const attention = useAttention(session, { worker: runs.worker, onWorkerPaused: runs.setPaused });
  const connections = useConnections(session, { withSecureCode: true });
  // Slice order is commit order: the worker status (runs) overrides the attention list's flag
  const { reconnecting } = useLiveSync(session, [connections.slice, attention.slice, runs.slice]);
  const skillsApi = useSkillsApi(session);
  const route = useFloorRoute();
  const { theme, toggleTheme } = useThemeMode();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [showAllShipped, setShowAllShipped] = useState(false);
  useAttentionTitle(attention.urgentCount);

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

  const model = useMemo(
    () => floorModel(runs.runs, runs.factories, attention.items),
    [runs.runs, runs.factories, attention.items]
  );
  // A repo filter narrows the runs, never what needs the owner (§2.3, D1)
  const inRepo = <T extends { repo: string | null }>(list: T[]) =>
    route.repoFilter ? list.filter((r) => r.repo === route.repoFilter) : list;
  const working = inRepo(model.working);
  const shipped = inRepo(model.shipped);
  const stopped = inRepo(model.stopped);

  const summary = connectionsSummary(connections);
  const ready = session.loadState !== "loading";
  const line = nextLine({
    loading: !ready,
    unreachable: session.loadState === "error" || runs.readFailed || reconnecting,
    secureCode: connections.secureCode?.state ?? null,
    githubConfigured: connections.githubConfigured,
    githubConnected: connections.githubLogin !== null,
    waiting: attention.urgentCount,
    paused: runs.worker.paused,
    queued: model.queued,
    workerOnline: runs.worker.online,
    heartbeatAgeSeconds: runs.worker.heartbeatAgeSeconds,
    working: model.working.length,
    shipped: model.shipped.length,
  });

  const { navigate } = route;
  const closeOverlay = useCallback(() => navigate({ overlay: null }), [navigate]);
  const togglePause = useCallback(() => void session.guard(runs.togglePause), [session, runs.togglePause]);

  const act = (kind: NextAction) => {
    if (kind === "retry") void session.refreshAll();
    else if (kind === "resume") togglePause();
    else if (kind === "review") document.getElementById("floor-section-needs")?.focus();
    else navigate({ overlay: "connections" });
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
      label: runs.worker.paused ? "Resume new runs" : "Pause new runs",
      run: togglePause,
    },
    { id: "floor-workstation", group: "Go to", label: "Open the workstation", run: () => (window.location.hash = "#attention") },
  ];

  const now = Date.now();
  const visibleShipped = showAllShipped ? shipped : shipped.slice(0, SHIPPED_PREVIEW);

  return (
    <>
    <div className="fp-shell" data-testid="floor-shell">
      <TopBar
        connections={summary}
        devMode={ready && session.devMode}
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
              {model.waiting.length > 0 && (
                <Section id="needs" label="Needs you" count={model.waiting.length}>
                  <ul className="fp-rows">
                    {model.waiting.map((w) => (
                      <WaitingRow key={w.item.id} waiting={w} now={now} />
                    ))}
                  </ul>
                </Section>
              )}

              <Section id="working" label="Working" count={working.length}>
                {working.length === 0 ? (
                  <p className="fp-empty">Nothing is running.</p>
                ) : (
                  <ul className="fp-rows">
                    {working.map((r) => (
                      <RunRow key={r.run.run_id} floorRun={r} now={now} workspaceHost={session.workspaceHost} />
                    ))}
                  </ul>
                )}
              </Section>

              <Section id="shipped" label="Shipped" count={shipped.length}>
                {shipped.length === 0 ? (
                  <p className="fp-empty">Pull requests land here.</p>
                ) : (
                  <>
                    <ul className="fp-rows">
                      {visibleShipped.map((r) => (
                        <RunRow key={r.run.run_id} floorRun={r} now={now} workspaceHost={session.workspaceHost} />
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
                      <RunRow key={r.run.run_id} floorRun={r} now={now} workspaceHost={session.workspaceHost} />
                    ))}
                  </ul>
                </details>
              )}
            </>
          )}
        </main>
      </div>

      <Overlay open={route.overlay === "connections"} kind="popover" title="Connections" onClose={closeOverlay}>
        <ConnectionsPopover connections={connections} owner={session.ownerUser} now={new Date(now)} />
      </Overlay>
      <Overlay open={route.overlay === "agent"} kind="sheet" title="Agent" onClose={closeOverlay}>
        <AgentSheet skillsApi={skillsApi} worker={runs.worker} onTogglePause={togglePause} />
      </Overlay>
    </div>
    {/* Outside the shell: the palette keeps the workstation's own button styles */}
    <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} commands={paletteCommands} />
    </>
  );
}
