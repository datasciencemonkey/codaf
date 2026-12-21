import { useCallback } from "react";
import type { AgentView } from "../api/views";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * What the agent has (`GET /api/agent`, `AgentView`): skills by source, the built-in switch,
 * where skills are stored, pending additions, the worker and the learned preferences. Polled
 * with the pinned tab.
 */
export interface AgentState extends ViewState<AgentView> {
  /** "Pause new runs" (spec §2.7 Work): the legacy worker route, then a full refresh. */
  setPaused(paused: boolean): Promise<void>;
}

export function useAgentView(session: Session): AgentState {
  const { api, live, csrfToken, notify, refreshAll } = session;
  // Polled, so a pause made in another tab shows before the owner acts on stale state
  const state = useView(useCallback(() => api.views.getAgent(), [api]), { poll: true });
  const setPaused = useCallback(
    async (paused: boolean) => {
      if (!live || !csrfToken) return;
      const reply = await api.runs.setWorkerPaused(paused, csrfToken);
      if (reply.ok) notify(paused ? "New runs are paused." : "New runs are on again.");
      else notify(`Couldn't ${paused ? "pause" : "resume"} new runs. ${reply.error}`, "err");
      await refreshAll();
    },
    [api, live, csrfToken, notify, refreshAll]
  );
  return { ...state, setPaused };
}
