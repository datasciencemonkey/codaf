import { useCallback, useState } from "react";

/**
 * Which half of the app is on screen (#378): the validation app every partner gets, or the
 * developer's Floor. Only a server with developer mode on (`/api/me`, #373) has a Floor to show.
 */
export type ViewMode = "validation" | "developer";

export const VIEW_STORAGE_KEY = "pf-view";

function storedView(): ViewMode {
  try {
    return window.localStorage.getItem(VIEW_STORAGE_KEY) === "developer" ? "developer" : "validation";
  } catch {
    return "validation";
  }
}

export interface ViewModeState {
  /**
   * The view on screen. Null while the owner's stored choice is the developer view and the server
   * has not said yet whether it has one.
   */
  view: ViewMode | null;
  /** The owner's choice, whatever the server offers. */
  choice: ViewMode;
  choose(view: ViewMode): void;
}

/** `developerMode` is what `/api/me` says; null until it has answered. */
export function useViewMode(developerMode: boolean | null): ViewModeState {
  const [choice, setChoice] = useState<ViewMode>(storedView);
  const choose = useCallback((next: ViewMode) => {
    setChoice(next);
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, next);
    } catch {
      // Storage unavailable: the choice holds until a reload
    }
  }, []);
  const view = choice === "validation" || developerMode === false ? "validation" : developerMode ? "developer" : null;
  return { view, choice, choose };
}
