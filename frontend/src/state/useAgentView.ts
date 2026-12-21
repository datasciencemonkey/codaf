import { useCallback, useEffect, useRef, useState } from "react";
import type { AgentView } from "../api/views";
import { agentAct, type AgentAction, type AgentOutcome } from "./agentActions";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/** How often the view is read while the built-in skills turn on (a background publish). */
const TURNING_ON_READ_MS = 2_000;

/**
 * What the agent has (`GET /api/agent`, `AgentView`): skills by source, the built-in switch,
 * where skills are stored, pending additions, the worker and the learned preferences. Polled
 * with the pinned tab, and every 2 s while the built-in skills turn on.
 */
export interface AgentState extends ViewState<AgentView> {
  /** "Pause new runs" (spec §2.7 Work): the legacy worker route, then a full refresh. */
  setPaused(paused: boolean): Promise<void>;
  /** One Agent sheet action (`agentActions.ts`), then the agent view reads again. Never rejects. */
  act(action: AgentAction): Promise<AgentOutcome>;
  /**
   * The built-in skills went from turning on back to off: the publish failed. The view carries
   * no reason, so the sheet can only say it didn't work.
   */
  turnOnFailed: boolean;
}

export function useAgentView(session: Session): AgentState {
  const { api, live, csrfToken, notify, refreshAll } = session;
  // Polled, so a pause made in another tab shows before the owner acts on stale state
  const state = useView(useCallback(() => api.views.getAgent(), [api]), { poll: true });
  const { view, slice } = state;

  const reload = useCallback(async () => (await slice.load())(), [slice]);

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

  // A turn-on this tab started, or saw running, is watched until it ends on or off
  const watching = useRef(false);
  const [turnOnFailed, setTurnOnFailed] = useState(false);
  const builtin = view?.builtin.state ?? null;
  useEffect(() => {
    if (builtin === "turning_on") watching.current = true;
    else if (builtin !== null && watching.current) {
      watching.current = false;
      setTurnOnFailed(builtin === "off");
    }
  }, [view, builtin]);

  useEffect(() => {
    if (builtin !== "turning_on") return;
    const id = window.setInterval(() => void reload(), TURNING_ON_READ_MS);
    return () => window.clearInterval(id);
  }, [builtin, reload]);

  const act = useCallback(
    async (action: AgentAction): Promise<AgentOutcome> => {
      const outcome = await agentAct(api, live ? csrfToken : "", action);
      if (outcome.ok && action.type === "turn_on_builtin") {
        watching.current = true;
        setTurnOnFailed(false);
      }
      // Done, refused or changed underneath: the sheet shows what the server holds now
      await reload();
      return outcome;
    },
    [api, live, csrfToken, reload]
  );

  return { ...state, setPaused, act, turnOnFailed };
}
