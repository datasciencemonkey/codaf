/**
 * The Floor's own route (Floorplan spec §2.1): one screen, with a focused run or an overlay in
 * the path and the filter, grouping and (development only) fake scenario in the query.
 *
 *   #floor                     the Floor
 *   #floor/run/<run_id>        that run focused
 *   #floor/connections         the Connections popover
 *   #floor/agent               the Agent sheet
 *   #floor/guardrails[/<id>]   the Guardrails sheet, optionally beside one run's counts (S6)
 *   #home[/<overlay>]          Home (#271), with the same overlays over it; a run is focused
 *                              only on the Floor
 *   #floor/archive             the Archive page, in place of the runs (#266)
 *   ?repo=<owner/repo>&group=status|repo&fake=<scenario>
 *
 * The bare URL opens the Floor (S9, #249); Home is reached from the brand and ⌘K.
 */
export type FloorOverlay = "connections" | "agent" | "guardrails";
export type FloorGroup = "status" | "repo";

export interface FloorRoute {
  focusedRunId: string | null;
  overlay: FloorOverlay | null;
  repoFilter: string | null;
  group: FloorGroup;
  /** A fake scenario name; honoured only in development builds (spec §7.1). */
  fake: string | null;
  /** The run whose guardrail counts opened the Guardrails sheet; absent otherwise. */
  guardrailsRunId?: string;
  /** Home (#271) instead of the Floor; absent on the Floor. */
  home?: true;
  /** The Archive page (#266) is shown instead of the runs; absent otherwise. */
  archive?: true;
}

export interface ParsedFloorHash {
  route: FloorRoute;
  /** The hash that names this route; differs from the input after a redirect. */
  canonical: string;
  /** The legacy hash was the old Chat: the agent panel opens docked. */
  agentDock: boolean;
  /** The query named a grouping (otherwise the owner's stored choice applies). */
  groupSet: boolean;
}

/** The retired Home page's in-page anchors (#run, #layers, …): each one opens the Floor. */
const HOME_SECTIONS = ["run", "layers", "back", "tracks", "before"] as const;

/**
 * Where each old workstation, Home and Launch hash lands on the Floor (§2.1, "after S9"), bare
 * (`#settings`) or under the Floor (`#floor/settings`): every URL opens the Floor since S9.
 */
export const LEGACY_FLOOR_REDIRECTS: Readonly<Record<string, { path: string; agentDock?: true }>> = {
  "": { path: "" },
  launch: { path: "" },
  ...Object.fromEntries(HOME_SECTIONS.map((id) => [id, { path: "" }])),
  workspace: { path: "", agentDock: true },
  attention: { path: "" },
  factories: { path: "" },
  settings: { path: "connections" },
  setup: { path: "connections" },
  "settings/connections": { path: "connections" },
  skills: { path: "agent" },
  preferences: { path: "agent" },
  "settings/preferences": { path: "agent" },
  // The terminal is hidden, not deleted (D2): no route reaches it
  terminal: { path: "" },
};

const OVERLAYS: ReadonlySet<string> = new Set<FloorOverlay>(["connections", "agent", "guardrails"]);

/** The hash for a route. Defaults (no filter, status grouping, no fake) are left out. */
export function floorHash(route: FloorRoute): string {
  // A focused run and the Archive (#266) are on the Floor
  const home = route.home === true && !route.focusedRunId && !route.archive;
  const path = route.focusedRunId
    ? `/run/${encodeURIComponent(route.focusedRunId)}`
    : route.overlay === "guardrails" && route.guardrailsRunId
      ? `/guardrails/${encodeURIComponent(route.guardrailsRunId)}`
      : route.overlay
        ? `/${route.overlay}`
        : route.archive
          ? "/archive"
          : "";
  const query = new URLSearchParams();
  if (route.repoFilter) query.set("repo", route.repoFilter);
  if (route.group === "repo") query.set("group", "repo");
  if (route.fake) query.set("fake", route.fake);
  const qs = query.toString();
  return `${home ? "#home" : "#floor"}${path}${qs ? `?${qs}` : ""}`;
}

/** A percent-decoded path segment, or null when it is malformed (it must never throw). */
function decodeSegment(segment: string): string | null {
  try {
    return decodeURIComponent(segment);
  } catch {
    return null;
  }
}

export function parseFloorHash(hash: string): ParsedFloorHash {
  const bare = hash.replace(/^#\/?/, "");
  const home = /^home(?=$|[/?])/.test(bare);
  const raw = home ? bare.replace(/^home\/?/, "") : bare.replace(/^floor\/?/, "");
  const [pathPart, queryPart = ""] = raw.split("?", 2);
  const path = pathPart.replace(/\/+$/, "");
  const query = new URLSearchParams(queryPart);
  const group: FloorGroup = query.get("group") === "repo" ? "repo" : "status";

  let focusedRunId: string | null = null;
  let overlay: FloorOverlay | null = null;
  let agentDock = false;
  let guardrailsRunId: string | null = null;
  let archive = false;
  const runMatch = path.match(/^run\/([^/]+)$/);
  const guardMatch = path.match(/^guardrails\/([^/]+)$/);
  if (guardMatch) {
    overlay = "guardrails";
    guardrailsRunId = decodeSegment(guardMatch[1]);
  } else if (runMatch) {
    // A malformed id (a bad %-escape) opens the plain Floor instead of throwing
    focusedRunId = decodeSegment(runMatch[1]);
  } else if (OVERLAYS.has(path)) {
    overlay = path as FloorOverlay;
  } else if (path === "archive") {
    archive = true;
  } else {
    // A legacy name maps through the table; anything else is unknown and opens the Floor
    const legacy = LEGACY_FLOOR_REDIRECTS[path];
    if (legacy?.path) overlay = legacy.path as FloorOverlay;
    agentDock = legacy?.agentDock === true;
  }

  const route: FloorRoute = {
    focusedRunId,
    overlay,
    repoFilter: query.get("repo") || null,
    group,
    fake: query.get("fake") || null,
    ...(guardrailsRunId ? { guardrailsRunId } : {}),
    // A run is only ever focused on the Floor, and the Archive is a Floor page: #home/run/<id>
    // and #home/archive open them there
    ...(home && !focusedRunId && !archive ? { home: true as const } : {}),
    ...(archive ? { archive: true as const } : {}),
  };
  return { route, canonical: floorHash(route), agentDock, groupSet: query.has("group") };
}

/**
 * The hash that opens the Guardrails sheet beside one run's counts (S6), keeping the filter, the
 * grouping and the fake: a plain link from anywhere a run's guardrails are shown.
 */
export function guardrailsHashFor(runId: string, current: string = window.location.hash): string {
  const { route } = parseFloorHash(current);
  return floorHash({ ...route, focusedRunId: null, overlay: "guardrails", guardrailsRunId: runId });
}
