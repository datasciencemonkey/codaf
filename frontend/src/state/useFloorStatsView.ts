import { useCallback } from "react";
import type { FloorStatsView } from "../api/views";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * The status chart's numbers (`GET /api/floor/stats`, `FloorStatsView`, #320): the pull requests
 * shipped today and on each of the last seven days, for the Floor and each repo, on the browser's
 * own clock. Polled with the pinned tab (15 s) and re-read with every refresh, as the runs are.
 */
export function useFloorStatsView(session: Session): ViewState<FloorStatsView> {
  const { api } = session;
  return useView(
    // Minutes east of UTC, read at each call: a DST change or a moved laptop is picked up
    useCallback(() => api.views.getFloorStats({ utcOffsetMinutes: -new Date().getTimezoneOffset() }), [api]),
    { poll: true }
  );
}
