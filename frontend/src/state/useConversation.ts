import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ApiError, TurnView } from "../api/types";
import { useConversationView } from "./useConversationView";
import type { Session } from "./useSession";

/**
 * The agent panel's conversation (Floorplan S2, #210; spec §2.5, D3): the owner's one
 * conversation with the main agent, as `TurnView`s only.
 *
 * - **Read** through `useConversationView` (`GET /api/conversation`), the newest page, then
 *   older pages on demand through its `older_cursor`. Every page read is merged by `turn_id`, so
 *   a page that slid forward never drops or doubles a turn.
 * - **Write** through `api.conversation.sendOwnerTurn` (one turn at a time) and follow the reply
 *   with `streamTurn`. The owner's message shows at once; the reply is the live turn until its
 *   stream ends, then the server's copy replaces it.
 * - **Resume:** a turn the view still reports in flight (`in_flight_turn_id`) after a reload is
 *   followed again, once.
 */
export interface ConversationState {
  /** Every loaded turn, oldest first: older pages, the newest page, then what is being sent. */
  turns: TurnView[];
  /** The agent turn still streaming, if any. */
  inFlight: TurnView | null;
  /** A turn is being sent or streamed: the composer waits for it. */
  busy: boolean;
  /** Null until the first read lands. */
  conversationId: string | null;
  loaded: boolean;
  /** The last read's error (the panel says so and offers to try again). */
  error: ApiError | null;
  hasOlder: boolean;
  loadingOlder: boolean;
  loadOlder(): Promise<void>;
  /** Send the owner's message; false when it was not sent (empty, busy, or not signed in yet). */
  send(text: string): Promise<boolean>;
  /** Send a failed message again (the error turn's "Try again"). */
  retry(agentTurnId: string): Promise<void>;
  /** Re-read the newest page. */
  reload(): Promise<void>;
}

const TURN_FAILED = "Couldn't finish that reply. Try again.";
const STREAM_LOST = "Lost the connection to this reply. Try again.";

/** `base` with `incoming` merged in by `turn_id`: known turns are replaced in place, new ones appended. */
function mergeNewer(base: TurnView[], incoming: TurnView[]): TurnView[] {
  const byId = new Map(incoming.map((t) => [t.turn_id, t]));
  const merged = base.map((t) => byId.get(t.turn_id) ?? t);
  const known = new Set(base.map((t) => t.turn_id));
  return [...merged, ...incoming.filter((t) => !known.has(t.turn_id))];
}

/** An older page in front of what is loaded, without the turns already there. */
function mergeOlder(older: TurnView[], base: TurnView[]): TurnView[] {
  const known = new Set(base.map((t) => t.turn_id));
  return [...older.filter((t) => !known.has(t.turn_id)), ...base];
}

function blankTurn(turnId: string, role: TurnView["role"], at: string): TurnView {
  return {
    turn_id: turnId,
    role,
    created_at: at,
    text: null,
    surface: null,
    status: "done",
    activity: null,
    started_at: null,
    error: null,
    approval_ids: [],
    run_ids: [],
  };
}

export function useConversation(session: Session): ConversationState {
  const { api, live, loadState, csrfToken, notify } = session;
  const { view, error, slice } = useConversationView(session);
  const [known, setKnown] = useState<TurnView[]>([]);
  // Turns being sent or streamed, newer than the server's copy until their stream ends
  const [local, setLocal] = useState<TurnView[]>([]);
  const [olderCursor, setOlderCursor] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [posting, setPosting] = useState(false);
  const cursorSet = useRef(false);
  const streams = useRef(new Map<string, () => void>());
  const resumed = useRef(new Set<string>());
  const seq = useRef(0);
  // Set at once, so a second Enter before the next render cannot send a second turn
  const sending = useRef(false);

  const reload = useCallback(async () => {
    (await slice.load())();
  }, [slice]);

  useEffect(() => {
    if (live && loadState === "ready") void reload();
  }, [live, loadState, reload]);

  // Merge every read of the newest page; the older cursor comes from the first one only (later
  // reads slide forward, and the pages already loaded sit before them)
  useEffect(() => {
    if (!view) return;
    setKnown((prev) => mergeNewer(prev, view.turns));
    if (!cursorSet.current) {
      cursorSet.current = true;
      setOlderCursor(view.older_cursor);
    }
    // A local turn gives way to the server's copy once that copy is finished and the stream has
    // ended; a dropped stream keeps its error while the server still says "streaming"
    const finished = new Set(view.turns.filter((t) => t.status !== "streaming").map((t) => t.turn_id));
    setLocal((prev) => prev.filter((t) => !finished.has(t.turn_id) || streams.current.has(t.turn_id)));
  }, [view]);

  useEffect(() => {
    const open = streams.current;
    return () => {
      for (const stop of open.values()) stop();
      open.clear();
    };
  }, []);

  const patchLocal = useCallback((turnId: string, patch: Partial<TurnView>) => {
    setLocal((prev) => prev.map((t) => (t.turn_id === turnId ? { ...t, ...patch, turn_id: turnId } : t)));
  }, []);

  /** Follow an agent turn's stream until it ends, then re-read the conversation. */
  const follow = useCallback(
    (turnId: string) => {
      if (streams.current.has(turnId)) return;
      let ended = false;
      const stop = api.conversation.streamTurn(
        turnId,
        (update) => patchLocal(turnId, update),
        (dropped) => {
          ended = true;
          streams.current.delete(turnId);
          if (dropped) patchLocal(turnId, { status: "error", error: STREAM_LOST });
          void reload();
        }
      );
      // A stream that could not open has already ended
      if (!ended) streams.current.set(turnId, stop);
    },
    [api, patchLocal, reload]
  );

  // A reply still streaming when the panel opened (a reload mid-turn): follow it, once
  const inFlightId = view?.in_flight_turn_id ?? null;
  useEffect(() => {
    if (!inFlightId || streams.current.has(inFlightId) || resumed.current.has(inFlightId)) return;
    resumed.current.add(inFlightId);
    const served = view?.turns.find((t) => t.turn_id === inFlightId);
    if (served) setLocal((prev) => (prev.some((t) => t.turn_id === inFlightId) ? prev : [...prev, served]));
    follow(inFlightId);
  }, [inFlightId, view, follow]);

  const turns = useMemo(() => {
    const localById = new Map(local.map((t) => [t.turn_id, t]));
    const knownIds = new Set(known.map((t) => t.turn_id));
    return [...known.map((t) => localById.get(t.turn_id) ?? t), ...local.filter((t) => !knownIds.has(t.turn_id))];
  }, [known, local]);

  const inFlight = useMemo(
    () => [...turns].reverse().find((t) => t.role === "agent" && t.status === "streaming") ?? null,
    [turns]
  );
  const busy = posting || inFlight !== null;

  const send = useCallback(
    async (raw: string) => {
      const text = raw.trim();
      if (!text || busy || sending.current || !live || !csrfToken) return false;
      sending.current = true;
      const n = (seq.current += 1);
      const now = new Date().toISOString();
      const ownerId = `local:${n}:owner`;
      setLocal((prev) => [...prev, { ...blankTurn(ownerId, "owner", now), text }]);
      setPosting(true);
      try {
        let reply;
        try {
          reply = await api.conversation.sendOwnerTurn(text, view?.conversation_id ?? null, csrfToken);
        } catch {
          reply = { ok: false as const, status: 0, error: TURN_FAILED };
        }
        if (!reply.ok || !reply.data) {
          const message = !reply.ok && reply.status > 0 && reply.status < 500 ? reply.error : TURN_FAILED;
          setLocal((prev) => [...prev, { ...blankTurn(`local:${n}`, "agent", now), status: "error", error: message }]);
          return true;
        }
        const { turnId, surface } = reply.data;
        const agent: TurnView = {
          ...blankTurn(turnId, "agent", now),
          surface: surface as TurnView["surface"],
          status: surface ? "done" : "streaming",
          started_at: now,
        };
        setLocal((prev) => [
          ...prev.map((t) => (t.turn_id === ownerId ? { ...t, turn_id: `${turnId}:owner` } : t)),
          agent,
        ]);
        resumed.current.add(turnId);
        if (surface) void reload();
        else follow(turnId);
        return true;
      } finally {
        sending.current = false;
        setPosting(false);
      }
    },
    [api, busy, live, csrfToken, view?.conversation_id, follow, reload]
  );

  const retry = useCallback(
    async (agentTurnId: string) => {
      const at = turns.findIndex((t) => t.turn_id === agentTurnId);
      const owner = at > 0 ? turns[at - 1] : null;
      if (!owner || owner.role !== "owner" || !owner.text) return;
      // A failed send is only ever local: drop it, then send the same words again
      setLocal((prev) => prev.filter((t) => t.turn_id !== agentTurnId && t.turn_id !== owner.turn_id));
      await send(owner.text);
    },
    [turns, send]
  );

  const loadOlder = useCallback(async () => {
    if (!olderCursor || loadingOlder) return;
    setLoadingOlder(true);
    try {
      const page = await api.views.getConversation({ before: olderCursor });
      setKnown((prev) => mergeOlder(page.turns, prev));
      setOlderCursor(page.older_cursor);
    } catch {
      notify("Couldn't load earlier messages. Try again.", "err");
    } finally {
      setLoadingOlder(false);
    }
  }, [api, olderCursor, loadingOlder, notify]);

  return {
    turns,
    inFlight,
    busy,
    conversationId: view?.conversation_id ?? null,
    loaded: view !== null,
    error,
    hasOlder: olderCursor !== null,
    loadingOlder,
    loadOlder,
    send,
    retry,
    reload,
  };
}
