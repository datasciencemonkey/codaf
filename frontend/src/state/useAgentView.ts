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
  /** "Pause new runs" from the Floor (the Next line, the palette): says how it went in a notice. */
  setPaused(paused: boolean): Promise<void>;
  /** One Agent sheet action (`agentActions.ts`), then the agent view reads again. Never rejects. */
  act(action: AgentAction): Promise<AgentOutcome>;
  /** Read the agent view again (the sheet's "Try again"). */
  reload(): Promise<void>;
  /**
   * The built-in skills went from turning on back to off while this page watched: the publish
   * failed just now (an alert). The reason, here or after a reload, is the view's
   * `builtin.failed_reason` (#233).
   */
  turnOnFailed: boolean;
}

export function useAgentView(session: Session): AgentState {
  const { api, live, csrfToken, notify, refreshAll } = session;
  // Polled, so a pause made in another tab shows before the owner acts on stale state
  const state = useView(useCallback(() => api.views.getAgent(), [api]), { poll: true });
  const { view, slice } = state;

  const reload = useCallback(async () => (await slice.load())(), [slice]);

  // A turn-on this tab started, or saw running, is watched until it ends on or off. A turn-on
  // is judged only from its own re-read on: a read from before it says "off" too.
  const watching = useRef(false);
  const judgeTurnOn = useRef(false);
  const [judged, setJudged] = useState(0);
  const [turnOnFailed, setTurnOnFailed] = useState(false);
  const builtin = view?.builtin.state ?? null;
  useEffect(() => {
    if (builtin === null) return;
    if (judgeTurnOn.current) {
      judgeTurnOn.current = false;
      watching.current = builtin === "turning_on";
      setTurnOnFailed(builtin === "off");
    } else if (builtin === "turning_on") watching.current = true;
    else if (watching.current) {
      watching.current = false;
      setTurnOnFailed(builtin === "off");
    }
  }, [view, builtin, judged]);

  useEffect(() => {
    if (builtin !== "turning_on") return;
    const id = window.setInterval(() => void reload(), TURNING_ON_READ_MS);
    return () => window.clearInterval(id);
  }, [builtin, reload]);

  const act = useCallback(
    async (action: AgentAction): Promise<AgentOutcome> => {
      const outcome = await agentAct(api, live ? csrfToken : "", action);
      const turnedOn = outcome.ok && action.type === "turn_on_builtin";
      if (turnedOn) setTurnOnFailed(false);
      // Done, refused or changed underneath: the sheet shows what the server holds now
      await reload();
      if (turnedOn) {
        judgeTurnOn.current = true;
        setJudged((n) => n + 1);
      }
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

  return { ...state, setPaused, act, reload, turnOnFailed };
}
