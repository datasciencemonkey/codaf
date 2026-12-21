import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ApprovalView, ConnectionsView, RunsView } from "../api/types";
import type { LiveSlice, Session } from "../state/useSession";
import { useView } from "../state/useView";
import { handOffToAgent } from "./agentHandoff";
import { firstRunGate, firstRunStep, type FirstRunMemory, type FirstRunStep } from "./firstRunStep";

/** Spec §2.9: once the tutorial ends or is skipped it never returns in this browser. */
export const FIRST_RUN_DONE_KEY = "pf-first-run-done";
/** The tutorial began in this browser, so its own first run does not count as "already had runs". */
export const FIRST_RUN_STARTED_KEY = "pf-first-run-started";

const SEND_FAILED = "Couldn't send that. Try again.";

function readMemory(): FirstRunMemory {
  try {
    if (window.localStorage.getItem(FIRST_RUN_DONE_KEY)) return "done";
    if (window.localStorage.getItem(FIRST_RUN_STARTED_KEY)) return "started";
  } catch {
    // Storage unavailable: the tutorial shows only while the install has no runs
  }
  return null;
}

function remember(memory: "started" | "done") {
  try {
    window.localStorage.setItem(memory === "done" ? FIRST_RUN_DONE_KEY : FIRST_RUN_STARTED_KEY, "1");
  } catch {
    // Storage unavailable
  }
}

export interface FirstRunState {
  /** The tutorial is on the Floor. */
  active: boolean;
  /**
   * No owner message yet: the centre composer is the composer and the Floor is the tutorial.
   * After the first send the Floor takes its normal shape under the station track (§2.9).
   */
  stage: boolean;
  step: FirstRunStep | null;
  /**
   * The agent panel waits: the stage owns the composer, or this browser may still be on its
   * first run and the runs have not been read yet (so the panel never flashes in and out).
   */
  holdsPanel: boolean;
  /** The conversation read, bound into the session's refresh until the tutorial is over. */
  slices: readonly LiveSlice[];
  sending: boolean;
  sendError: string | null;
  /** Hand the owner's first message to the agent panel, which sends it. */
  send(text: string, from: DOMRect | null): Promise<boolean>;
  /** "Skip the walkthrough": it ends for good. */
  skip(): void;
  /** Close the finished tutorial (it was already remembered as done when the run shipped). */
  finish(): void;
}

/**
 * The first-run tutorial's state (Floorplan spec §2.9, S6 #224), from the views the Floor
 * already reads plus the owner's conversation (`GET /api/conversation`), which it reads only
 * until the tutorial is over.
 *
 * The first message is handed to the agent panel (`agentHandoff.ts`), which sends it through
 * its own conversation: one send path, one conversation, and the panel keeps the reply (and its
 * "Try again") from there on.
 */
export function useFirstRun(
  session: Session,
  {
    runs,
    pending,
    connections,
  }: { runs: RunsView | null; pending: readonly ApprovalView[]; connections: ConnectionsView | null }
): FirstRunState {
  const { api } = session;
  const [memory, setMemory] = useState(readMemory);
  const conversation = useView(useCallback(() => api.views.getConversation(), [api]), { poll: true });
  const gate = firstRunGate(memory, runs);

  // An empty install starts the tutorial here; an install that already had runs never sees it
  useEffect(() => {
    if (memory !== null) return;
    if (gate === "show") remember("started");
    if (gate === "hide") remember("done");
    if (gate !== "wait") setMemory(gate === "show" ? "started" : "done");
  }, [gate, memory]);

  const [steppedIn, setSteppedIn] = useState(false);
  const [handedOff, setHandedOff] = useState(false);
  const [finished, setFinished] = useState(false);
  const view = conversation.view;
  const step = useMemo(
    () =>
      gate === "show"
        ? firstRunStep({
            ready: connections?.ready_for_runs ?? null,
            ownerTurns: view ? view.turns.filter((t) => t.role === "owner").length : null,
            agentAnswering: Boolean(view?.in_flight_turn_id),
            runs: runs?.runs ?? [],
            pending,
            steppedIn,
          })
        : null,
    [gate, connections, view, runs, pending, steppedIn]
  );
  // A step in that arose stays on the track once it is decided
  if (step?.ask && !steppedIn) setSteppedIn(true);

  // The tutorial ends for good at the first shipped run; it stays up until the owner closes it
  const collected = step !== null && step.current === null;
  useEffect(() => {
    if (collected) remember("done");
  }, [collected]);

  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const send = useCallback(
    async (text: string, from: DOMRect | null) => {
      if (inFlight.current || !text.trim()) return false;
      inFlight.current = true;
      setSending(true);
      setSendError(null);
      try {
        if (!(await handOffToAgent({ text, from }))) {
          setSendError(SEND_FAILED);
          return false;
        }
        // The backend accepted the turn: the composer has gone to the agent
        setHandedOff(true);
        (await conversation.slice.load())();
        return true;
      } catch {
        setSendError(SEND_FAILED);
        return false;
      } finally {
        inFlight.current = false;
        setSending(false);
      }
    },
    [conversation.slice]
  );

  const skip = useCallback(() => {
    remember("done");
    setMemory("done");
  }, []);
  const finish = useCallback(() => setFinished(true), []);

  const active = step !== null && !finished;
  const asked = step?.stations.find((s) => s.id === "ask")?.done ?? false;
  return {
    active,
    stage: active && !asked && !handedOff,
    holdsPanel: (active && !asked && !handedOff) || (gate === "wait" && memory !== "done"),
    step: active ? step : null,
    slices: memory === "done" ? [] : [conversation.slice],
    sending,
    sendError,
    send,
    skip,
    finish,
  };
}
