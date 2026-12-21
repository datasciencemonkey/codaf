import { useCallback, useLayoutEffect, useMemo, useSyncExternalStore } from "react";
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
    if (hash !== parsed.canonical) window.history.replaceState(null, "", parsed.canonical);
  }, [hash, parsed.canonical]);

  const navigate = useCallback(
    (patch: Partial<FloorRoute>) => {
      const next = { ...route, ...patch };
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
    [route]
  );

  return { ...route, agentDock: parsed.agentDock, navigate };
}
