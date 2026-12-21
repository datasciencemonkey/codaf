import { PartyFactMark } from "../components/PartyFactMark";
import { MoonIcon, SlidersIcon, SunIcon } from "../components/Icons";
import type { ThemeMode } from "./theme";
import type { ConnectionsSummary } from "./connectionsText";

/**
 * The Floor's top bar (spec §2.10): the mark and name, the one Connections control, ⌘K, the
 * theme and the Agent sheet. No refresh button: data refreshes itself, and a failure shows in
 * the Next line with "Try again". The mark and name link Home (#271); on the Floor they are
 * the page's h1, and on Home its display line is.
 */
export interface TopBarProps {
  /** Home is the page under the bar. */
  home: boolean;
  /** Home's hash, keeping a development fake. */
  homeHref: string;
  connections: ConnectionsSummary;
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

export function TopBar({
  home,
  homeHref,
  connections,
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
        {home ? <div className="fp-brand">{brand}</div> : <h1 className="fp-brand">{brand}</h1>}
        {devMode && <span className="fp-tag fp-dev">Dev mode</span>}
      </div>
      <div className="fp-bar-mid">
        <ConnectionsControl connections={connections} onOpen={onOpenConnections} />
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
        <button type="button" className="fp-agent-btn" aria-haspopup="dialog" onClick={onOpenAgent}>
          <span className="fp-agent-word">Agent</span>
          <SlidersIcon size={14} />
        </button>
      </div>
    </header>
  );
}
