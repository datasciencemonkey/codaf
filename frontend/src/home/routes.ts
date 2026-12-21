/**
 * Which page a URL hash opens (design spec §5).
 *
 * Home and Launch render outside the workstation shell. Every hash the workstation already
 * understands (`#attention`, `#workspace`, `#settings/preferences`, …) and every unknown hash
 * still goes to the workstation, which keeps its own routing and its Attention Queue fallback.
 */
export type PageRoute = "home" | "launch" | "workstation" | "floor";

/** The pages drawn by PageShell, outside the workstation. */
export type ShellPage = Exclude<PageRoute, "workstation" | "floor">;

/** In-page anchors on Home. Following one must not leave Home for the workstation. */
export const HOME_SECTIONS = ["run", "layers", "back", "tracks", "before"] as const;

export const PAGE_HASH: Record<ShellPage, string> = { home: "#home", launch: "#launch" };

/** Where "Open workstation" goes. */
export const WORKSTATION_HASH = "#workspace";

export function resolvePageRoute(hash: string): PageRoute {
  // Same normalisation as the workstation's readHashRoute: `#/terminal` == `#terminal`
  const raw = hash.replace(/^#\/?/, "");
  if (raw === "" || raw === "home") return "home";
  if (raw === "launch") return "launch";
  // The Floorplan preview (spec §2.1, D7): `#floor`, `#floor/<path>` and `#floor?<query>`
  if (/^floor(?:[/?]|$)/.test(raw)) return "floor";
  if ((HOME_SECTIONS as readonly string[]).includes(raw)) return "home";
  return "workstation";
}
