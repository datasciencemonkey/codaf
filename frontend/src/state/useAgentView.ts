import { useCallback } from "react";
import type { AgentView } from "../api/views";
import { agentAct, type AgentAction, type AgentOutcome } from "./agentActions";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * What the agent has (`GET /api/agent`, `AgentView`): skills by source, the built-in pack's
 * switch, where skills are stored, pending additions, the worker, the learned preferences and
 * the install readout. Polled with the pinned tab.
 */
export interface AgentState extends ViewState<AgentView> {
  /** "Pause new runs" from the Floor (the Next line, the palette): says how it went in a notice. */
  setPaused(paused: boolean): Promise<void>;
  /** One Agent sheet action (`agentActions.ts`), then the agent view reads again. Never rejects. */
  act(action: AgentAction): Promise<AgentOutcome>;
  /** Read the agent view again (the sheet's "Try again"). */
  reload(): Promise<void>;
}

export function useAgentView(session: Session): AgentState {
  const { api, live, csrfToken, notify, refreshAll } = session;
  // Polled, so a pause made in another tab shows before the owner acts on stale state
  const state = useView(useCallback(() => api.views.getAgent(), [api]), { poll: true });
  const { slice } = state;

  const reload = useCallback(async () => (await slice.load())(), [slice]);

  const act = useCallback(
    async (action: AgentAction): Promise<AgentOutcome> => {
      const outcome = await agentAct(api, live ? csrfToken : "", action);
      // Done, refused or changed underneath: the sheet shows what the server holds now
      await reload();
      return outcome;
    },
    [api, live, csrfToken, reload]
  );

  const setPaused = useCallback(
    async (paused: boolean) => {
      if (!live || !csrfToken) return;
      const outcome = await act({ type: "set_paused", paused });
      notify(outcome.ok ? outcome.said : outcome.error, outcome.ok ? "ok" : "err");
      // The Next line reads the worker from this view; the rest of the Floor reads again too
      await refreshAll();
    },
    [act, live, csrfToken, notify, refreshAll]
  );

  return { ...state, setPaused, act, reload };
}
