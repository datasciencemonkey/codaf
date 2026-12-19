import { createContext, useContext, type ReactNode } from "react";
import { ThemeToggle } from "../components/ThemeToggle";
import { PAGE_HASH, WORKSTATION_HASH, type ShellPage } from "./routes";
import { useThemeMode, type ThemeMode } from "./theme";
import "./home.css";

/** Top-bar links per page: Home's five in-page sections (§6.1), Launch's way back (§7.1). */
const NAV: Record<ShellPage, { label: string; links: { label: string; href: string }[] }> = {
  home: {
    label: "On this page",
    links: [
      { label: "How a run goes", href: "#run" },
      { label: "Guardrails", href: "#layers" },
      { label: "What comes back", href: "#back" },
      { label: "Tracks", href: "#tracks" },
      { label: "Before you start", href: "#before" },
    ],
  },
  launch: {
    label: "Pages",
    links: [{ label: "How it works", href: PAGE_HASH.home }],
  },
};

interface PageTheme {
  theme: ThemeMode;
  toggleTheme: () => void;
}

const PageThemeContext = createContext<PageTheme | null>(null);

/** The current theme, for page content that draws in theme colours (detector, Rive slots). */
export function usePageTheme(): PageTheme {
  const value = useContext(PageThemeContext);
  if (!value) throw new Error("usePageTheme must be used inside <PageShell>");
  return value;
}

/** The PartyFact mark: three concentric circles (reference.html). */
function Mark() {
  return (
    <svg
      className="pf-mark-icon"
      viewBox="0 0 22 22"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      aria-hidden="true"
      focusable="false"
    >
      <circle cx="11" cy="11" r="10" />
      <circle cx="11" cy="11" r="5.5" />
      <circle cx="11" cy="11" r="1.8" fill="currentColor" stroke="none" />
    </svg>
  );
}

export interface PageShellProps {
  page: ShellPage;
  /** The page itself (Home's stage and sections, Launch's stage), drawn under the top bar. */
  children?: ReactNode;
}

/**
 * The frame Home and Launch render in, outside the workstation shell (design spec §5): the
 * `.pf-page` root that scopes the --pf-* tokens, the 68px top bar laid over the page, and the
 * theme (shared with the workstation through `codaf-theme`).
 */
export function PageShell({ page, children }: PageShellProps) {
  const themeState = useThemeMode();
  const nav = NAV[page];
  return (
    <PageThemeContext.Provider value={themeState}>
      <div className="pf-page" data-page={page}>
        <header className="pf-bar">
          <a className="pf-mark" href={PAGE_HASH.home}>
            <Mark />
            PartyFact
          </a>
          <nav className="pf-bar-nav" aria-label={nav.label}>
            {nav.links.map((link) => (
              <a key={link.label} href={link.href}>
                {link.label}
              </a>
            ))}
          </nav>
          <div className="pf-bar-actions">
            <a className="pf-bar-ghost" href={WORKSTATION_HASH}>
              Open workstation
            </a>
            <ThemeToggle
              theme={themeState.theme}
              onToggle={themeState.toggleTheme}
              className="pf-theme-toggle"
            />
          </div>
        </header>
        <main className="pf-main">{children}</main>
      </div>
    </PageThemeContext.Provider>
  );
}
