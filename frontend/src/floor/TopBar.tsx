import { PartyFactMark } from "../components/PartyFactMark";
import { MoonIcon, SlidersIcon, SunIcon } from "../components/Icons";
import type { ThemeMode } from "./theme";
import type { ViewMode } from "../state/useViewMode";
import type { ConnectionsSummary } from "./connectionsText";

/**
 * The Floor's top bar (spec §2.10): the mark and name, the one Connections control, ⌘K, the
 * theme and the Agent sheet. No refresh button: data refreshes itself, and a failure shows in
 * the Next line with "Try again". The mark and name link Home (#271) and are every page's h1:
 * the same element on both, so a keyboard user who follows the link keeps their focus on it.
 *
 * The validation view (#378) has no Connections; a server with developer mode on adds the view
 * switch, in the same place in both views.
 */
export interface TopBarProps {
  /** Home is the page under the bar. */
  home: boolean;
  /** Home's hash, keeping a development fake. */
  homeHref: string;
  /** Null in the validation view: it has no sign-in of its own. */
  connections: ConnectionsSummary | null;
  /** The view on screen, for the switch; null when this server has one view only. */
  view: ViewMode | null;
  onChooseView(view: ViewMode): void;
  devMode: boolean;
  theme: ThemeMode;
  onToggleTheme(): void;
  onOpenConnections(): void;
  onOpenPalette(): void;
  onOpenAgent(): void;
}

/** Two dots joined by a hairline; a word only when something is needed (§2.6). */
export function ConnectionsControl({ connections, onOpen }: { connections: ConnectionsSummary; onOpen(): void }) {
  const both = connections.databricks === "on" && connections.github === "connected";
  return (
    <button
      type="button"
      className="fp-conn"
      data-databricks={connections.databricks}
      data-github={connections.github}
      aria-label={connections.label}
      aria-haspopup="dialog"
      onClick={onOpen}
    >
      <span className="fp-conn-dot" data-for="databricks" aria-hidden="true" />
      <span className="fp-conn-name" aria-hidden="true">
        Databricks
      </span>
      <span className={both ? "fp-conn-link is-joined" : "fp-conn-link"} aria-hidden="true" />
      <span className="fp-conn-dot" data-for="github" aria-hidden="true" />
      <span className="fp-conn-name" aria-hidden="true">
        GitHub
      </span>
      {connections.need && (
        <span className="fp-conn-need" aria-hidden="true">
          {connections.need}
        </span>
      )}
      <svg className="fp-conn-caret" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
        <path d="M2.5 4 5 6.5 7.5 4" fill="none" stroke="currentColor" strokeWidth="1.25" />
      </svg>
    </button>
  );
}

const VIEWS: readonly { view: ViewMode; word: string }[] = [
  { view: "validation", word: "Validation" },
  { view: "developer", word: "Developer" },
];

/** Validation or Developer: which screens are shown (#378). Nothing stops or restarts. */
function ViewSwitch({ view, onChoose }: { view: ViewMode; onChoose(view: ViewMode): void }) {
  return (
    <div className="fp-view" role="group" aria-label="View">
      {VIEWS.map((v) => (
        <button
          key={v.view}
          type="button"
          className="fp-view-option"
          aria-pressed={view === v.view}
          onClick={() => {
            if (view !== v.view) onChoose(v.view);
          }}
        >
          {v.word}
        </button>
      ))}
    </div>
  );
}

export function TopBar({
  home,
  homeHref,
  connections,
  view,
  onChooseView,
  devMode,
  theme,
  onToggleTheme,
  onOpenConnections,
  onOpenPalette,
  onOpenAgent,
}: TopBarProps) {
  const themeLabel = `Switch to ${theme === "light" ? "dark" : "light"} theme`;
  const brand = (
    <a className="fp-brand-link" href={homeHref} aria-current={home ? "page" : undefined}>
      <PartyFactMark className="fp-brand-mark" />
      <span className="fp-brand-name">PartyFact</span>
    </a>
  );
  return (
    <header className="fp-bar">
      <div className="fp-bar-start">
        <h1 className="fp-brand">{brand}</h1>
        {view && <ViewSwitch view={view} onChoose={onChooseView} />}
        {devMode && <span className="fp-tag fp-dev">Dev mode</span>}
      </div>
      <div className="fp-bar-mid">
        {connections && <ConnectionsControl connections={connections} onOpen={onOpenConnections} />}
      </div>
      <div className="fp-bar-end">
        <button type="button" className="fp-kbd-btn" onClick={onOpenPalette} aria-label="Command palette">
          <kbd className="fp-kbd">⌘K</kbd>
        </button>
        <button
          type="button"
          className="fp-icon-btn"
          aria-label={themeLabel}
          title={themeLabel}
          data-testid="theme-toggle"
          onClick={onToggleTheme}
        >
          {theme === "light" ? <MoonIcon size={15} /> : <SunIcon size={15} />}
        </button>
        <button type="button" className="fp-agent-btn" aria-label="Agent" aria-haspopup="dialog" onClick={onOpenAgent}>
          <span className="fp-agent-word">Agent</span>
          <SlidersIcon size={14} />
        </button>
      </div>
    </header>
  );
}
