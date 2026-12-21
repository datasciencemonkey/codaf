import { useCallback } from "react";
import type { RunsView } from "../api/views";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * The Floor's runs (`GET /api/floor`, `RunsView`): every unfinished run plus the newest page of
 * Shipped, newest first, with the per-repo counts. Polled with the pinned tab (15 s).
 * Cancel and retry still use the legacy writes (`useRuns`, `api.runs`).
 */
export function useRunsView(session: Session): ViewState<RunsView> {
  const { api } = session;
  return useView(useCallback(() => api.views.listRuns(), [api]), { poll: true });
}
