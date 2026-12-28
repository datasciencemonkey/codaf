import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { CommandPalette, type PaletteCommand } from "../components/CommandPalette";
import { useThemeMode } from "./theme";
import { developerView, ValidationHome } from "../editions";
import { useAgentView } from "../state/useAgentView";
import { useEarlierConversations } from "../state/useEarlierConversations";
import { useLiveSync, useSession } from "../state/useSession";
import { useViewMode, type ViewMode } from "../state/useViewMode";
import { AgentPanel } from "./AgentPanel";
import { AgentSheet } from "./AgentSheet";
import { openAgentComposer } from "./agentHandoff";
import { connectionsSummary } from "./connectionsText";
import { FromDeveloper, NO_TURNS_YET, useDeveloperStore, type DeveloperPart } from "./developerPart";
import { readFirstRunMemory } from "./firstRunMemory";
import { floorHash, type FloorRoute } from "./floorRoute";
import { useLazyPart } from "./lazyPart";
import { Overlay } from "./Overlay";
import { RestartNotice } from "./RestartNotice";
import { TopBar } from "./TopBar";
import { useFloorRoute } from "./useFloorRoute";
import "./floor.css";

/**
 * The shell both parts of the app share (#394): the top bar, the page, the agent panel and sheet,
 * and ⌘K. The session, the conversation and the panel live here, above both views (#378), so a
 * switch never stops a reply or drops what the owner typed.
 *
 * The validation view is the whole app for a partner. A server with developer mode on adds the
 * switch, and the developer screens (`DeveloperView`), which are downloaded the first time they are
 * chosen. They stay mounted from then on, but while the validation view is up they ask for nothing
 * and time nothing. What they add to the shell comes through `FromDeveloper`.
 */
export function FloorShell() {
  const session = useSession({ live: true });
  const mode = useViewMode(session.developerMode);
  const { choice, choose } = mode;
  // A server that can't say it has a developer view doesn't get one
  const view = mode.view ?? (session.loadState === "error" ? "validation" : null);
  const developer = view === "developer";
  const agent = useAgentView(session);
  // New conversation and Earlier conversations (#303): the panel's menu and the sheet share it
  const earlier = useEarlierConversations(session);
  const store = useDeveloperStore();
  const screens = useLazyPart(developerView, developer);
  // Mounted the first time it is shown, then kept: the owner's place, a sign-in under way
  const [opened, setOpened] = useState(false);
  if (developer && screens.part && !opened) setOpened(true);
  const DeveloperView = opened ? screens.part : null;
  useLiveSync(
    session,
    // The validation view reads what every edition has: the agent (the panel reads its own turns)
    (developerMode) => (developerMode && choice === "developer" ? [...(store.get()?.slices ?? []), agent.slice] : [agent.slice]),
    // The developer screens poll for themselves
    { timed: false }
  );
  const route = useFloorRoute();
  // The address follows the view: `#validations`, or where the owner was on the developer side
  const { replace } = route;
  const developerRoute = useRef<FloorRoute | null>(null);
  // The validation that was open when the owner left for the developer side (#379)
  const openValidation = useRef<string | undefined>(undefined);
  const routeNow = useRef<FloorRoute>(route);
  routeNow.current = route;
  const onValidations = route.validations === true;
  useLayoutEffect(() => {
    const { fake, overlay, ...rest } = routeNow.current;
    const blank = { focusedRunId: null, repoFilter: null, group: "status", fake } as const;
    if (view === "validation" && !onValidations) {
      developerRoute.current = { ...rest, fake, overlay };
      replace({ ...blank, overlay: overlay === "agent" ? "agent" : null, validations: true, validation: openValidation.current });
    } else if (view === "developer" && onValidations) {
      openValidation.current = rest.validation;
      replace(developerRoute.current ?? { ...blank, overlay: null, home: true });
    }
  }, [view, onValidations, replace]);
  // Back in the developer view, everything it shows is read again at once
  const [returns, setReturns] = useState(0);
  const { refreshAll } = session;
  useEffect(() => {
    if (returns > 0) void refreshAll();
  }, [returns, refreshAll]);
  const chooseView = (next: ViewMode) => {
    choose(next);
    if (next === "developer") setReturns((n) => n + 1);
  };
  const { theme, toggleTheme } = useThemeMode();
  // The open validation's card in the chat (#379): the page that is open puts it there
  const [stepCard, setStepCard] = useState<ReactNode>(null);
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

  const { navigate } = route;
  const closeOverlay = useCallback(() => navigate({ overlay: null }), [navigate]);

  // The first-run stage owns the composer; so may an unread install, but never once the panel has
  // been up in the validation view (#378): holding it would drop what the owner was typing
  const panelShown = useRef(false);
  if (view === "validation" || screens.failures > 0) panelShown.current = true;
  const heldBy = (part: DeveloperPart | null) => {
    if (view === "validation") return false;
    if (part?.stageHasComposer) return true;
    // Until the developer screens are there, only a browser past the tutorial shows the panel
    return !panelShown.current && (part ? part.mayHoldPanel : readFirstRunMemory() !== "done");
  };

  // Home (#271): the brand links it; its second action opens the agent's composer, which is on
  // the Floor's first-run stage while the tutorial holds the panel
  const homeHref = floorHash({ ...route, home: true, focusedRunId: null, overlay: null, archive: undefined });
  const askAgent = () => {
    if (openAgentComposer()) return;
    navigate({ home: undefined });
    window.setTimeout(() => document.querySelector<HTMLElement>(".fp-beam-input")?.focus(), 0);
  };

  const themeCommand: PaletteCommand = {
    id: "floor-theme",
    group: "View",
    label: `Switch to ${theme === "light" ? "dark" : "light"} theme`,
    run: toggleTheme,
  };
  const agentCommand: PaletteCommand = {
    id: "floor-agent",
    group: "Go to",
    label: "Agent settings",
    run: () => navigate({ overlay: "agent" }),
  };
  const viewCommands: PaletteCommand[] = session.developerMode
    ? [
        {
          id: "floor-view",
          group: "View",
          label: developer ? "Switch to the validation view" : "Switch to the developer view",
          run: () => chooseView(developer ? "validation" : "developer"),
        },
      ]
    : [];
  const validationCommands: PaletteCommand[] = [
    { id: "validation-ask", group: "Go to", label: "Ask the agent", run: askAgent },
    agentCommand,
    ...viewCommands,
    themeCommand,
  ];
  const basicCommands = [agentCommand, ...viewCommands, themeCommand];
  // Until the developer screens are there, their controls wait for them; once a load has failed there
  // is nothing for a run chip or Connections to open, so they are not offered
  const failed = screens.failures > 0;
  const turnsOf = (part: DeveloperPart | null) => (view === "validation" ? null : (part?.turns ?? (failed ? null : NO_TURNS_YET)));

  return (
    <>
    {DeveloperView && <DeveloperView session={session} agent={agent} route={route} onScreen={developer} onAskAgent={askAgent} store={store} />}
    <div className="fp-shell" data-testid="floor-shell">
      <FromDeveloper store={store}>
        {(part) => (
          <TopBar
            home={route.home === true || onValidations}
            homeHref={view !== "validation" ? homeHref : floorHash({ ...route, validations: true, validation: undefined, overlay: null })}
            connections={developer ? (part?.connections ?? (failed ? null : connectionsSummary(null))) : null}
            view={session.developerMode ? view : null}
            onChooseView={chooseView}
            devMode={developer && (part?.devMode ?? false)}
            theme={theme}
            onToggleTheme={toggleTheme}
            onOpenConnections={() => navigate({ overlay: "connections" })}
            onOpenPalette={() => setPaletteOpen(true)}
            onOpenAgent={() => navigate({ overlay: "agent" })}
          />
        )}
      </FromDeveloper>
      {/* #336: over every page and sheet once a write can't recover from a restart */}
      <RestartNotice />

      {/* One stage for every page: the agent panel's dim and inert stay on it across a switch */}
      <div className={route.home || view === "validation" ? "fp-stage fp-home" : "fp-stage"}>
        {view === "validation" ? (
          <ValidationHome
            unreachable={session.loadState === "error" || agent.error !== null}
            onRetry={() => void session.refreshAll()}
            notice={session.notice}
            onDismissNotice={session.dismissNotice}
            onAskAgent={askAgent}
            onCard={setStepCard}
          />
        ) : (
          <FromDeveloper store={store}>
            {(part) => part?.page ?? <Waiting forScreens={developer} loading={screens.loading} failures={screens.failures} onRetry={screens.retry} />}
          </FromDeveloper>
        )}
      </div>

      <FromDeveloper store={store}>
        {(part) => (
          <AgentPanel
            session={session}
            agent={agent.view?.agent ?? null}
            agentDock={route.agentDock}
            held={heldBy(part)}
            developer={turnsOf(part)}
            card={stepCard}
            onFocusRun={(runId) => navigate({ focusedRunId: runId })}
            onOpenSettings={() => navigate({ overlay: "agent" })}
            earlier={earlier}
          />
        )}
      </FromDeveloper>

      <FromDeveloper store={store}>{(part) => part?.popover}</FromDeveloper>
      <Overlay open={route.overlay === "agent"} kind="sheet" title="Agent" onClose={closeOverlay}>
        <FromDeveloper store={store}>
          {(part) => (
            <AgentSheet
              agent={agent}
              conversations={{
                earlier,
                workspaceHost: session.workspaceHost,
                onFocusRun: (runId) => navigate({ overlay: null, focusedRunId: runId }),
                developer: turnsOf(part),
              }}
              developer={view !== "validation"}
              sections={view === "validation" ? null : (part?.agentSheet ?? null)}
            />
          )}
        </FromDeveloper>
      </Overlay>
      <FromDeveloper store={store}>{(part) => part?.sheet}</FromDeveloper>
    </div>
    {/* Outside the shell: the palette keeps its own button styles (styles.css) */}
    <FromDeveloper store={store}>
      {(part) => (
        <CommandPalette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
          commands={
            view === "validation"
              ? validationCommands
              : (part?.commands({ agent: agentCommand, view: viewCommands, theme: themeCommand }) ?? basicCommands)
          }
        />
      )}
    </FromDeveloper>
    </>
  );
}

/**
 * The page while the developer screens are on their way: blank as the first read is, in words only
 * once it takes long, and a plain message with a retry when they could not be downloaded.
 */
function Waiting({ forScreens, loading, failures, onRetry }: { forScreens: boolean; loading: boolean; failures: number; onRetry(): void }) {
  if (!forScreens || failures === 0) {
    return (
      <main className="fp-floor fp-waiting" aria-label="PartyFact" aria-busy="true">
        {forScreens && <p className="fp-muted fp-late">Loading the developer view…</p>}
      </main>
    );
  }
  return (
    <main className="fp-floor fp-waiting" aria-label="PartyFact" aria-busy={loading || undefined}>
      <p className="fp-toast" data-tone="err" role="alert">
        <span>
          {failures === 1
            ? "The developer view didn't load. Check your connection, then try again."
            : "The developer view still didn't load. Try again, or reload the page."}
        </span>
        {/* aria-disabled, not disabled: the button keeps focus while it tries */}
        <button type="button" className="fp-text-btn" aria-disabled={loading || undefined} onClick={onRetry}>
          {loading ? "Trying again…" : "Try again"}
        </button>
      </p>
    </main>
  );
}
