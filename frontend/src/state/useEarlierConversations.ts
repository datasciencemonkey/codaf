import { useCallback, useRef, useState } from "react";
import { ApiError, type ConversationView, type EarlierConversationsView } from "../api/types";
import { newConversation, type AgentOutcome } from "./agentActions";
import type { Session } from "./useSession";

/**
 * New conversation and Earlier conversations (#303): one state for the agent panel's menu and
 * the Agent sheet, so a fresh start from either place reaches both.
 *
 * - `startNew()` is `POST /api/conversation/new`. Each success bumps `started`: the panel reads
 *   its conversation again on it (`useConversation` starts over on a new `conversation_id`), and
 *   the list is read again if it was shown.
 * - The list (`GET /api/conversation/earlier`) is read when the sheet shows it, never polled:
 *   earlier conversations are read-only, so only a new start changes it.
 * - `open(id)` reads one earlier conversation's newest page; `loadOlder()` pages back. Its turns
 *   are shown read-only; their approvals and runs resolve through the Floor's own state.
 */
export interface EarlierOpened {
  conversationId: string;
  view: ConversationView | null;
  error: string | null;
  loadingOlder: boolean;
  /** The last older page that could not be read (the turns already shown stay). */
  olderError: string | null;
}

export interface EarlierConversationsState {
  list: EarlierConversationsView | null;
  listError: string | null;
  /** Read the list (the sheet calls it when it shows the section). */
  load(): Promise<void>;
  opened: EarlierOpened | null;
  open(conversationId: string): Promise<void>;
  close(): void;
  loadOlder(): Promise<void>;
  /**
   * Read the newest page of `conversationId` again, if it is still the open one (after a
   * decision on one of its cards); older pages already loaded stay.
   */
  reloadOpened(conversationId: string): Promise<void>;
  /** A start is on its way. */
  starting: boolean;
  /** How many new conversations this tab started: the panel reads again on each. */
  started: number;
  startNew(): Promise<AgentOutcome>;
}

const READ_FAILED = "Couldn't load earlier conversations. Try again.";
const OLDER_FAILED = "Couldn't load earlier messages. Try again.";
const OPEN_FAILED = "Couldn't load this conversation. Try again.";

const words = (err: unknown, fallback: string) =>
  err instanceof ApiError && err.status === 404 ? "This conversation isn't there any more." : fallback;

export function useEarlierConversations(session: Session): EarlierConversationsState {
  const { api, live, csrfToken } = session;
  const [list, setList] = useState<EarlierConversationsView | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [opened, setOpened] = useState<EarlierOpened | null>(null);
  const [starting, setStarting] = useState(false);
  const [started, setStarted] = useState(0);
  // The newest open wins: an older read that lands late never replaces it
  const openSeq = useRef(0);
  const listSeq = useRef(0);
  const startingRef = useRef(false);

  const load = useCallback(async () => {
    const n = (listSeq.current += 1);
    try {
      const next = await api.views.listEarlierConversations();
      if (n !== listSeq.current) return;
      setList(next);
      setListError(null);
    } catch (err) {
      if (n === listSeq.current) setListError(words(err, READ_FAILED));
    }
  }, [api]);

  const read = useCallback(
    async (conversationId: string, n: number) => {
      try {
        const view = await api.views.getEarlierConversation(conversationId);
        if (n === openSeq.current) setOpened({ conversationId, view, error: null, loadingOlder: false, olderError: null });
      } catch (err) {
        if (n === openSeq.current) {
          setOpened({ conversationId, view: null, error: words(err, OPEN_FAILED), loadingOlder: false, olderError: null });
        }
      }
    },
    [api]
  );

  const open = useCallback(
    async (conversationId: string) => {
      const n = (openSeq.current += 1);
      setOpened({ conversationId, view: null, error: null, loadingOlder: false, olderError: null });
      await read(conversationId, n);
    },
    [read]
  );

  // The open conversation as of now, not as of the render that captured a callback
  const openedId = useRef<string | null>(null);
  openedId.current = opened?.conversationId ?? null;
  const reloadOpened = useCallback(
    async (conversationId: string) => {
      if (openedId.current !== conversationId) return;
      const n = openSeq.current;
      try {
        const page = await api.views.getEarlierConversation(conversationId);
        if (n !== openSeq.current) return;
        // Merged by turn id: the newest page's copies replace theirs, older pages stay
        setOpened((cur) => {
          if (!cur?.view || cur.conversationId !== conversationId) return cur;
          const fresh = new Map(page.turns.map((t) => [t.turn_id, t]));
          const known = new Set(cur.view.turns.map((t) => t.turn_id));
          const turns = [...cur.view.turns.map((t) => fresh.get(t.turn_id) ?? t), ...page.turns.filter((t) => !known.has(t.turn_id))];
          return { ...cur, view: { ...cur.view, turns } };
        });
      } catch {
        // The cards already shown stay; their receipts come from the approvals state
      }
    },
    [api]
  );

  const close = useCallback(() => {
    openSeq.current += 1;
    setOpened(null);
  }, []);

  const loadOlder = useCallback(async () => {
    const at = opened;
    const cursor = at?.view?.older_cursor;
    if (!at || !cursor || at.loadingOlder) return;
    const n = openSeq.current;
    setOpened({ ...at, loadingOlder: true, olderError: null });
    try {
      const page = await api.views.getEarlierConversation(at.conversationId, { before: cursor });
      if (n !== openSeq.current) return;
      setOpened((cur) =>
        cur && cur.view
          ? {
              ...cur,
              loadingOlder: false,
              view: { ...cur.view, turns: [...page.turns.filter((t) => !cur.view!.turns.some((k) => k.turn_id === t.turn_id)), ...cur.view.turns], older_cursor: page.older_cursor },
            }
          : cur
      );
    } catch {
      if (n === openSeq.current) setOpened((cur) => (cur ? { ...cur, loadingOlder: false, olderError: OLDER_FAILED } : cur));
    }
  }, [api, opened]);

  const startNew = useCallback(async (): Promise<AgentOutcome> => {
    if (startingRef.current) return { ok: false, error: "Already starting a new conversation." };
    startingRef.current = true;
    setStarting(true);
    try {
      const outcome = await newConversation(api, live ? csrfToken : "");
      if (outcome.ok) {
        setStarted((n) => n + 1);
        // Always: a first read still on its way may have been answered before the start
        void load();
      }
      return outcome;
    } finally {
      startingRef.current = false;
      setStarting(false);
    }
  }, [api, live, csrfToken, load]);

  return { list, listError, load, opened, open, close, loadOlder, reloadOpened, starting, started, startNew };
}
