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
  /** The conversation read, bound into the session's full refresh while the tutorial shows. */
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
    runsFailed,
    pending,
    connections,
    paused = false,
  }: {
    runs: RunsView | null;
    /** The runs view could not be read: the tutorial cannot know, so it holds nothing back. */
    runsFailed: boolean;
    pending: readonly ApprovalView[];
    connections: ConnectionsView | null;
    /** Another view is on screen (#378): the tutorial keeps its place and reads nothing. */
    paused?: boolean;
  }
): FirstRunState {
  const { api, loadState } = session;
  const [memory, setMemory] = useState(readMemory);
  const conversation = useView(useCallback(() => api.views.getConversation(), [api]));
  const gate = firstRunGate(memory, runs);
  const showing = gate === "show";

  // Only a Floor that shows the tutorial reads the conversation: once when it first shows, then
  // with the session's refreshes (an install with runs, or past the tutorial, never asks). Its
  // poll commits a failure instead of throwing: one failing read must never stall the whole
  // Floor's live updates (the session's poll is all-or-nothing)
  const { slice } = conversation;
  const polled = useMemo<LiveSlice>(() => ({ load: slice.load, poll: slice.load }), [slice]);
  useEffect(() => {
    if (showing && !paused && loadState === "ready") void slice.load().then((commit) => commit());
  }, [showing, paused, loadState, slice]);

  // An empty install starts the tutorial here; an install that already had runs never sees it.
  // Only ever from nothing: this effect can run after the owner already skipped (React runs a
  // render's effects in a later task once the render was slow, and the Skip button was on
  // screen in between), and a stale "started" must never bring the tutorial back
  useEffect(() => {
    if (memory !== null || gate === "wait") return;
    const next = gate === "show" ? "started" : "done";
    if (readMemory() === null) remember(next);
    setMemory((now) => now ?? next);
  }, [gate, memory]);

  const [steppedIn, setSteppedIn] = useState(false);
  const [handedOff, setHandedOff] = useState(false);
  // After the hand-off, until the owner's turn is in the conversation view
  const [awaitingTurn, setAwaitingTurn] = useState(false);
  const [finished, setFinished] = useState(false);
  const view = conversation.view;
  const step = useMemo(
    () =>
      gate === "show"
        ? firstRunStep({
            connected: connections
              ? connections.databricks.background.state === "on" && connections.github.state === "connected"
              : null,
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
        // The panel has it: the composer has gone to the agent
        setHandedOff(true);
        setAwaitingTurn(true);
        return true;
      } catch {
        setSendError(SEND_FAILED);
        return false;
      } finally {
        inFlight.current = false;
        setSending(false);
      }
    },
    []
  );

  // The view lists a turn once its reply surface is stored, a moment after the send: read again
  // every 2 s until the owner's turn is there, for 20 s at most (the 15 s poll after that)
  const asked = step?.stations.find((s) => s.id === "ask")?.done ?? false;
  useEffect(() => {
    if (!awaitingTurn || paused) return;
    if (asked) {
      setAwaitingTurn(false);
      return;
    }
    let tries = 0;
    const read = () => void slice.load().then((commit) => commit());
    read();
    const id = window.setInterval(() => {
      tries += 1;
      read();
      if (tries >= 10) window.clearInterval(id);
    }, 2000);
    return () => window.clearInterval(id);
  }, [awaitingTurn, asked, paused, slice]);

  const skip = useCallback(() => {
    remember("done");
    setMemory("done");
  }, []);
  const finish = useCallback(() => setFinished(true), []);

  const active = step !== null && !finished;
  return {
    active,
    stage: active && !asked && !handedOff,
    holdsPanel: (active && !asked && !handedOff) || (gate === "wait" && memory !== "done" && !runsFailed),
    step: active ? step : null,
    slices: showing ? [polled] : [],
    sending,
    sendError,
    send,
    skip,
    finish,
  };
}
