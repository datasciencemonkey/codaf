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
 *   followed again; a stream that drops while the server still runs the turn is followed again
 *   (up to `MAX_FOLLOWS` opens), so "Try again" is offered only once the turn is really lost.
 * - **One conversation:** the 202's `conversation_id` is used for the next turn before the next
 *   read lands; if the newest conversation changes (the old workstation, until #206), the panel
 *   starts over on it.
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
  /** The first read landed and its turns are in `turns`. */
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

/** A follow of one reply's stream, plus up to two more after it drops while the server still runs it. */
const MAX_FOLLOWS = 3;

/**
 * `base` with `incoming` merged in by `turn_id`: known turns are replaced in place, new ones
 * appended. A finished turn never goes back to "streaming" (a slower, older read).
 */
function mergeNewer(base: TurnView[], incoming: TurnView[]): TurnView[] {
  const byId = new Map(incoming.map((t) => [t.turn_id, t]));
  const merged = base.map((t) => {
    const next = byId.get(t.turn_id);
    return !next || (next.status === "streaming" && t.status !== "streaming") ? t : next;
  });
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
  const { api, live, loadState, csrfToken, notify, refreshAll } = session;
  const { view, error, slice } = useConversationView(session);
  const [known, setKnown] = useState<TurnView[]>([]);
  // The first read's turns are merged in: until then the panel shows neither turns nor "empty"
  const [merged, setMerged] = useState(false);
  // Turns being sent or streamed, newer than the server's copy until their stream ends
  const [local, setLocal] = useState<TurnView[]>([]);
  const [olderCursor, setOlderCursor] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [posting, setPosting] = useState(false);
  const cursorSet = useRef(false);
  const streams = useRef(new Map<string, () => void>());
  // How many times each reply's stream has been opened in this mount
  const follows = useRef(new Map<string, number>());
  const seq = useRef(0);
  // Set at once, so a second Enter before the next render cannot send a second turn
  const sending = useRef(false);
  // The conversation the owner is in: the 202's id counts before the next read lands
  const conversationRef = useRef<string | null>(null);
  const shownConversation = useRef<string | null>(null);
  const reads = useRef(0);

  // Only the newest read commits: reloads fired from a stream's end, a reply and a decision can
  // land out of order
  const reload = useCallback(async () => {
    const n = (reads.current += 1);
    const commit = await slice.load();
    if (n === reads.current) commit();
  }, [slice]);

  useEffect(() => {
    if (live && loadState === "ready") void reload();
  }, [live, loadState, reload]);

  // Merge every read of the newest page; the older cursor comes from the first one only (later
  // reads slide forward, and the pages already loaded sit before them)
  useEffect(() => {
    if (!view) return;
    // Another conversation became the newest (the old workstation, until #206): start over
    const switched = shownConversation.current !== null && view.conversation_id !== shownConversation.current;
    if (view.conversation_id) {
      shownConversation.current = view.conversation_id;
      conversationRef.current = view.conversation_id;
    }
    if (switched) {
      cursorSet.current = false;
      setLocal((prev) => prev.filter((t) => streams.current.has(t.turn_id)));
    }
    setKnown((prev) => mergeNewer(switched ? [] : prev, view.turns));
    setMerged(true);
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

  /**
   * Follow an agent turn's stream until it ends, then re-read the conversation. A reply that
   * names approvals or runs also refreshes the Floor, so its cards and bays show at once.
   * A stream that drops is checked against the server: still running means follow it again (up
   * to `MAX_FOLLOWS`), never a second turn; finished means the server's copy; else the error.
   */
  const follow = useCallback(
    (turnId: string) => {
      if (streams.current.has(turnId)) return;
      follows.current.set(turnId, (follows.current.get(turnId) ?? 0) + 1);
      let ended = false;
      let linked = false;
      const stop = api.conversation.streamTurn(
        turnId,
        (update) => {
          if (update.approval_ids?.length || update.run_ids?.length) linked = true;
          patchLocal(turnId, update);
        },
        (dropped) => {
          ended = true;
          streams.current.delete(turnId);
          if (linked) void refreshAll();
          if (!dropped) {
            void reload();
            return;
          }
          void (async () => {
            let page = null;
            try {
              page = await api.views.getConversation();
            } catch {
              // Can't tell: say the connection was lost
            }
            if (page?.in_flight_turn_id === turnId && (follows.current.get(turnId) ?? 0) < MAX_FOLLOWS) {
              follow(turnId);
              return;
            }
            const served = page?.turns.find((t) => t.turn_id === turnId);
            if (!served || served.status === "streaming") patchLocal(turnId, { status: "error", error: STREAM_LOST });
            void reload();
          })();
        }
      );
      // A stream that could not open has already ended
      if (!ended) streams.current.set(turnId, stop);
    },
    [api, patchLocal, reload, refreshAll]
  );

  // A reply still streaming when the panel opened (a reload mid-turn): follow it
  const inFlightId = view?.in_flight_turn_id ?? null;
  useEffect(() => {
    if (!inFlightId || streams.current.has(inFlightId) || follows.current.has(inFlightId)) return;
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
          reply = await api.conversation.sendOwnerTurn(text, conversationRef.current, csrfToken);
        } catch {
          reply = { ok: false as const, status: 0, error: TURN_FAILED };
        }
        if (!reply.ok || !reply.data) {
          const message = !reply.ok && reply.status > 0 && reply.status < 500 ? reply.error : TURN_FAILED;
          setLocal((prev) => [...prev, { ...blankTurn(`local:${n}`, "agent", now), status: "error", error: message }]);
          return true;
        }
        const { turnId, surface, conversationId } = reply.data;
        conversationRef.current = conversationId ?? conversationRef.current;
        const agent: TurnView = {
          ...blankTurn(turnId, "agent", now),
          surface: surface as TurnView["surface"],
          status: surface ? "done" : "streaming",
          started_at: now,
        };
        // An earlier message that never got through (still a `local:` id) is dropped once a newer
        // one does, so it never sits under the newer exchange
        setLocal((prev) => [
          ...prev
            .filter((t) => !t.turn_id.startsWith("local:") || t.turn_id === ownerId)
            .map((t) => (t.turn_id === ownerId ? { ...t, turn_id: `${turnId}:owner` } : t)),
          agent,
        ]);
        if (surface) void reload();
        else follow(turnId);
        return true;
      } finally {
        sending.current = false;
        setPosting(false);
      }
    },
    [api, busy, live, csrfToken, follow, reload]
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
    loaded: merged,
    error,
    hasOlder: olderCursor !== null,
    loadingOlder,
    loadOlder,
    send,
    retry,
    reload,
  };
}
