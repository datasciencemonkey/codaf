import { useCallback, useLayoutEffect, useMemo, useRef, useSyncExternalStore } from "react";
import { floorHash, parseFloorHash, type FloorGroup, type FloorRoute } from "./floorRoute";

export const GROUP_STORAGE_KEY = "pf-floor-group";

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

const readHash = () => window.location.hash;

function storedGroup(): FloorGroup {
  try {
    return window.localStorage.getItem(GROUP_STORAGE_KEY) === "repo" ? "repo" : "status";
  } catch {
    return "status";
  }
}

export interface FloorRouteState extends FloorRoute {
  /** The legacy hash that opened the Floor was the old Chat: dock the agent panel. */
  agentDock: boolean;
  /** Go to the route with `patch` applied (a history entry, so Back closes an overlay). */
  navigate(patch: Partial<FloorRoute>): void;
  /** Put `route` in the address in place of the current one: no history entry (a view switch, #378). */
  replace(route: FloorRoute): void;
}

/**
 * The Floor's route from the hash (spec §2.1). A legacy or unknown path is replaced in place
 * with its Floor destination; the grouping persists in `localStorage["pf-floor-group"]`.
 */
export function useFloorRoute(): FloorRouteState {
  const hash = useSyncExternalStore(subscribe, readHash, () => "#floor");
  const parsed = useMemo(() => parseFloorHash(hash), [hash]);
  const route = useMemo<FloorRoute>(
    () => (parsed.groupSet ? parsed.route : { ...parsed.route, group: storedGroup() }),
    [parsed]
  );

  useLayoutEffect(() => {
    // Only while the address is still the one this render read: the shell may have moved it on
    // already (the validation view, #378), and this hook also runs in its parent
    if (hash !== parsed.canonical && window.location.hash === hash) window.history.replaceState(null, "", parsed.canonical);
  }, [hash, parsed.canonical]);

  // The old Chat's hash asks for the docked agent once; the replace above must not lose that
  const agentDock = useRef(false);
  if (parsed.agentDock) agentDock.current = true;

  // navigate reads the route as it is when called: a write's follow-up (#266) runs after an
  // await, and must not undo where the owner went meanwhile
  const current = useRef(route);
  current.current = route;
  const navigate = useCallback(
    (patch: Partial<FloorRoute>) => {
      const route = current.current;
      // One path at a time: opening an overlay leaves a focused run, and focusing a run closes one;
      // the Archive page (#266) gives way to both, and opening it closes them
      const next: FloorRoute = {
        ...route,
        ...(patch.overlay ? { focusedRunId: null, archive: undefined } : {}),
        ...(patch.focusedRunId ? { overlay: null, archive: undefined } : {}),
        // The Archive is on the Floor, not Home
        ...(patch.archive ? { focusedRunId: null, overlay: null, home: undefined } : {}),
        // Going Home leaves the run, any overlay and the Archive behind
        ...(patch.home ? { focusedRunId: null, overlay: null, archive: undefined } : {}),
        ...patch,
      };
      // A filter, a grouping or a focused run is about the runs: they are on the Floor (#271)
      if (!patch.home && (patch.focusedRunId || patch.repoFilter || patch.group)) delete next.home;
      if (!next.home) delete next.home;
      if (!next.archive) delete next.archive;
      if (patch.group) {
        try {
          window.localStorage.setItem(GROUP_STORAGE_KEY, patch.group);
        } catch {
          // Storage unavailable: the hash still carries it
        }
      }
      const target = floorHash(next);
      if (target === window.location.hash) return;
      // pushState, so Back closes an overlay, plus the one hashchange it does not fire itself
      window.history.pushState(null, "", target);
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    },
    []
  );

  const replace = useCallback((next: FloorRoute) => {
    const target = floorHash(next);
    if (target === window.location.hash) return;
    window.history.replaceState(null, "", target);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }, []);

  return { ...route, agentDock: agentDock.current, navigate, replace };
}
