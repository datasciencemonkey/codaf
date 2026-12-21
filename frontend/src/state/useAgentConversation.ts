import { useCallback, useEffect, useMemo, useRef, useState, type Dispatch, type SetStateAction } from "react";
import type { A2UIEnvelope, ConversationSummary, PromptMode } from "../api/types";
import { launchPrompt, peekChatHandoff, takeChatHandoff } from "../home/handoff";
import type { LiveSlice, Session } from "./useSession";

/** One rendered turn: the owner's prompt and the agent's A2UI card. */
export interface WorkspaceTurn {
  id: string;
  mode: PromptMode;
  prompt: string;
  envelope: A2UIEnvelope;
}

/** The thread on screen. `view` bumps on every switch (History, New Thread). */
export interface ShownThread {
  conversationId: string | null;
  view: number;
}

/** The single in-flight turn, bound to the thread it was sent from (#100). */
export interface LiveTurn {
  /** One per submit, so a finished turn's handlers become no-ops. */
  token: number;
  /** Null until the 202 names a fresh thread's conversation. */
  conversationId: string | null;
  view: number;
  mode: PromptMode;
  prompt: string;
  surfaceId: string | null;
  /** Latest streamed card, so reopening the thread mid-flight still shows the turn. */
  lastEnvelope: A2UIEnvelope | null;
}

/** Upsert a streamed A2UI envelope by surface_id so live SSE frames morph one turn in place. */
export function upsertStreamedTurn(
  prev: WorkspaceTurn[],
  env: A2UIEnvelope,
  mode: PromptMode,
  prompt: string
): WorkspaceTurn[] {
  const idx = prev.findIndex((t) => t.id === env.surface_id);
  if (idx >= 0) {
    if (env.envelope_seq < prev[idx].envelope.envelope_seq) return prev;
    const next = [...prev];
    next[idx] = { ...next[idx], envelope: env };
    return next;
  }
  return [...prev, { id: env.surface_id, mode, prompt, envelope: env }];
}

/** A turn is on screen while its thread is: never switched away from, or reopened from History. */
export function isTurnOnScreen(
  turn: Pick<LiveTurn, "conversationId" | "view">,
  shown: ShownThread
): boolean {
  return (
    turn.view === shown.view ||
    (turn.conversationId !== null && turn.conversationId === shown.conversationId)
  );
}

/**
 * The conversation with the main agent (#201): saved threads, the one in-flight turn and its
 * A2UI stream, the composer draft, and the Launch page's hand-off. One turn runs at a time; its
 * stream keeps filling its own thread while the owner looks at another.
 */
export interface AgentConversationState {
  mode: PromptMode;
  setMode(mode: PromptMode): void;
  /** The composer draft. */
  prompt: string;
  setPrompt: Dispatch<SetStateAction<string>>;
  conversations: ConversationSummary[];
  /** The thread on screen; null for a fresh one. */
  conversationId: string | null;
  turns: WorkspaceTurn[];
  liveTurn: LiveTurn | null;
  /** The in-flight turn belongs to the thread on screen. */
  liveTurnOnScreen: boolean;
  /** A turn is in flight somewhere (one at a time). */
  submitting: boolean;
  /** The in-flight turn's card is already on screen (its prompt row is drawn by the card). */
  activeSurfaceStreaming: boolean;
  turnElapsedSec: number;
  turnError: string | null;
  /** Send `text` (default: the draft) in `mode` (default: the current mode). */
  submit(text?: string, mode?: PromptMode): Promise<void>;
  newThread(): void;
  /** Show a saved thread; the last click wins over a slower earlier load. */
  openThread(conversationId: string): Promise<void>;
  refreshConversations(): Promise<void>;
  /** A catalog action from a rendered card, bound to the envelope the owner saw. */
  sendSurfaceEvent(envelope: A2UIEnvelope, action: string, payload: Record<string, unknown>): Promise<void>;
  slice: LiveSlice;
}

const ACTIVE_KEY = "codaf-active-conversation";

export function useAgentConversation(
  session: Session,
  {
    factoryId,
    acceptLaunchHandoff = false,
  }: {
    /** The factory a new turn targets, or null. */
    factoryId: string | null;
    /** Take a request the Launch page handed over (design spec §7.4) and send it once ready. */
    acceptLaunchHandoff?: boolean;
  }
): AgentConversationState {
  const { api, live, csrfToken, loadState, notify, guard, refreshAll } = session;
  // Launch and the workstation are never mounted together, so the request waits outside React;
  // peek here, take it once it is sent below.
  const [launchTurn] = useState(() => (acceptLaunchHandoff ? peekChatHandoff() : null));
  const [mode, setMode] = useState<PromptMode>(launchTurn ? "plan_coding" : "ask_genie");
  const [prompt, setPrompt] = useState("");
  const [liveTurn, setLiveTurnState] = useState<LiveTurn | null>(null);
  const submitting = liveTurn !== null;
  const [turnElapsedSec, setTurnElapsedSec] = useState(0);
  const [turnError, setTurnError] = useState<string | null>(null);
  const [shown, setShownState] = useState<ShownThread>(() => {
    // A launched request opens its own thread, not the one the owner had open last
    if (launchTurn) return { conversationId: null, view: 0 };
    let stored: string | null = null;
    try {
      stored = window.localStorage.getItem(ACTIVE_KEY);
    } catch {
      // Storage unavailable
    }
    return { conversationId: stored, view: 0 };
  });
  const conversationId = shown.conversationId;
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [turns, setTurns] = useState<WorkspaceTurn[]>([]);
  // Stream handlers outlive renders, so they read the shown thread and the live turn from refs
  const shownRef = useRef(shown);
  const liveTurnRef = useRef<LiveTurn | null>(null);
  // The last finished turn: a thread reopened as it finished may load a copy saved just before it
  const recentTurnRef = useRef<LiveTurn | null>(null);
  const turnTokenRef = useRef(0);
  // Last History click wins: an earlier, slower load never replaces a newer thread
  const detailReqRef = useRef(0);
  const streamRef = useRef<EventSource | null>(null);
  const restoredRef = useRef(launchTurn !== null);
  const launchSentRef = useRef(false);

  const setShown = useCallback((next: ShownThread) => {
    shownRef.current = next;
    setShownState(next);
  }, []);
  const setLiveTurn = useCallback((next: LiveTurn | null) => {
    liveTurnRef.current = next;
    setLiveTurnState(next);
  }, []);
  const showThread = useCallback(
    (convId: string | null, nextTurns: WorkspaceTurn[]) => {
      setShown({ conversationId: convId, view: shownRef.current.view + 1 });
      setTurns(nextTurns);
    },
    [setShown]
  );

  useEffect(() => () => streamRef.current?.close(), []);

  useEffect(() => {
    if (!submitting) {
      setTurnElapsedSec(0);
      return;
    }
    setTurnElapsedSec(1);
    const id = window.setInterval(() => setTurnElapsedSec((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [submitting]);

  useEffect(() => {
    try {
      if (conversationId) window.localStorage.setItem(ACTIVE_KEY, conversationId);
      else window.localStorage.removeItem(ACTIVE_KEY);
    } catch {
      // Ignore storage failures
    }
  }, [conversationId]);

  const refreshConversations = useCallback(async () => {
    try {
      const read = await api.conversation.list();
      if (read.data) setConversations(read.data);
    } catch {
      // Ignore transient conversation list errors
    }
  }, [api]);

  const slice = useMemo<LiveSlice>(
    () => ({
      async load() {
        const read = await api.conversation.list();
        return () => {
          if (read.data) setConversations(read.data);
        };
      },
    }),
    [api]
  );

  const openThread = useCallback(
    async (convId: string) => {
      const req = ++detailReqRef.current;
      try {
        const read = await api.conversation.get(convId);
        if (req !== detailReqRef.current) return;
        if (!read.data) {
          // A remembered thread that no longer exists falls back to a fresh one
          if (read.status === 404 && shownRef.current.conversationId === convId) {
            showThread(null, []);
          } else {
            notify("Could not load conversation history", "err");
          }
          return;
        }
        const data = read.data;
        let restored: WorkspaceTurn[] = (data.turns ?? []).map((t) => ({
          id: t.surface_id,
          mode: t.mode === "plan_coding" ? "plan_coding" : "ask_genie",
          prompt: t.prompt ?? "",
          envelope: t.envelope,
        }));
        // A running turn is saved only when it ends, and one that just ended may be missing from
        // this response too: keep its live card (same surface_id, so a saved copy is not doubled)
        const liveCopy = liveTurnRef.current ?? recentTurnRef.current;
        if (liveCopy?.lastEnvelope && liveCopy.conversationId === data.conversation_id) {
          restored = upsertStreamedTurn(restored, liveCopy.lastEnvelope, liveCopy.mode, liveCopy.prompt);
        }
        showThread(data.conversation_id, restored);
        // The composer continues in the mode of the thread's last turn
        const lastMode = restored.length > 0 ? restored[restored.length - 1].mode : data.mode;
        if (lastMode === "plan_coding" || lastMode === "ask_genie") setMode(lastMode);
        setTurnError(null);
      } catch {
        if (req === detailReqRef.current) notify("Could not load conversation history", "err");
      }
    },
    [api, notify, showThread]
  );

  // Restore the last active Lakebase conversation once after live state loads (B3)
  useEffect(() => {
    if (live && loadState === "ready" && !restoredRef.current && conversationId && turns.length === 0) {
      restoredRef.current = true;
      void openThread(conversationId);
    }
  }, [live, loadState, conversationId, turns.length, openThread]);

  const newThread = useCallback(() => {
    // A running turn keeps streaming into its own conversation; only the screen changes
    detailReqRef.current += 1;
    showThread(null, []);
    setTurnError(null);
  }, [showThread]);

  const submit = async (overridePrompt?: string, overrideMode?: PromptMode) => {
    const cleanPrompt = (overridePrompt ?? prompt).trim();
    const activeMode = overrideMode ?? mode;
    if (!cleanPrompt) return;
    setTurnError(null);

    if (live) {
      if (!csrfToken) {
        setTurnError("Session not ready yet. Retry loading PartyFact before submitting a turn.");
        return;
      }
      // One turn at a time: its stream may still be finishing in a thread the user left
      if (liveTurnRef.current) {
        notify("Wait for the running turn to finish before sending another", "err");
        return;
      }
      // A live turn supersedes the one-time reload restore. Otherwise the first turn of a
      // fresh session (conversation_id arrives while turns are still empty) triggers the
      // restore effect, whose late GET of the not-yet-persisted conversation wipes the turn.
      // A restore already in flight still lands: it merges this turn's live card.
      restoredRef.current = true;
      const sentFrom = shownRef.current;
      const token = ++turnTokenRef.current;
      setLiveTurn({
        token,
        conversationId: sentFrom.conversationId,
        view: sentFrom.view,
        mode: activeMode,
        prompt: cleanPrompt,
        surfaceId: null,
        lastEnvelope: null,
      });
      setPrompt("");
      // Every handler below is bound to this turn and does nothing once it has finished
      const current = () => (liveTurnRef.current?.token === token ? liveTurnRef.current : null);
      const patchTurn = (patch: Partial<LiveTurn>) => {
        const cur = current();
        if (cur) setLiveTurn({ ...cur, ...patch });
      };
      const onScreen = () => {
        const cur = current();
        return cur !== null && isTurnOnScreen(cur, shownRef.current);
      };
      // The server names a fresh thread's conversation; it is adopted only if still on screen
      const bindConversation = (convId: string) => {
        const cur = current();
        if (!cur || cur.conversationId) return;
        const adopt = isTurnOnScreen(cur, shownRef.current);
        setLiveTurn({ ...cur, conversationId: convId });
        if (adopt) setShown({ ...shownRef.current, conversationId: convId });
      };
      const reportError = (message: string) => {
        if (onScreen()) setTurnError(message);
        else notify(message, "err");
      };
      try {
        const reply = await api.conversation.sendTurn(
          {
            mode: activeMode,
            prompt: cleanPrompt,
            factory_id: factoryId,
            conversation_id: sentFrom.conversationId,
          },
          csrfToken
        );
        if (!reply.ok) {
          reportError(reply.error);
          return;
        }
        const data = reply.data;
        if (!data) throw new Error("Network error submitting turn");

        if ("conversation_id" in data && typeof data.conversation_id === "string" && data.conversation_id) {
          bindConversation(data.conversation_id);
        }
        if ("surface_id" in data && typeof data.surface_id === "string" && data.surface_id) {
          patchTurn({ surfaceId: data.surface_id });
        }

        // Frames for a thread the user left only refresh the live copy, never the screen
        let listed = false;
        const appendEnvelope = (env: A2UIEnvelope) => {
          if (env.conversation_id) bindConversation(env.conversation_id);
          const visible = onScreen();
          patchTurn({ lastEnvelope: env });
          if (visible) setTurns((prev) => upsertStreamedTurn(prev, env, activeMode, cleanPrompt));
          // The conversation row exists by the first frame: list a new thread so the user can
          // switch away and back while it runs
          if (!listed) {
            listed = true;
            void refreshConversations();
          }
        };

        if (reply.status === 202 && "stream_url" in data && data.stream_url) {
          await new Promise<void>((resolve, reject) => {
            streamRef.current?.close();
            const es = api.conversation.openTurnStream(data.stream_url);
            if (!es) {
              resolve();
              return;
            }
            streamRef.current = es;
            es.addEventListener("a2ui", (ev: MessageEvent) => {
              try {
                appendEnvelope(JSON.parse(String(ev.data)) as A2UIEnvelope);
              } catch {
                // ignore malformed frame
              }
            });
            es.addEventListener("end", () => {
              es.close();
              if (streamRef.current === es) streamRef.current = null;
              resolve();
            });
            es.onerror = () => {
              es.close();
              if (streamRef.current === es) streamRef.current = null;
              reject(new Error("A2UI live stream disconnected"));
            };
          });
        } else {
          appendEnvelope(data as A2UIEnvelope);
        }
        // Wherever the user is now, History picks up the finished turn
        void refreshConversations();
      } catch (err) {
        reportError(err instanceof Error ? err.message : "Network error submitting turn");
      } finally {
        const finished = current();
        if (finished) {
          recentTurnRef.current = finished;
          setLiveTurn(null);
        }
      }
      return;
    }

    // Standalone unit-test mode without HTTP server
    const nextSeq = turns.length + 1;
    const env: A2UIEnvelope = {
      envelope_seq: nextSeq,
      surface_id: `surf_local_${nextSeq}`,
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: `surf_local_${nextSeq}`,
          components: [
            {
              id: "root",
              component: "Card",
              props: { title: activeMode === "ask_genie" ? "Genie One" : "CoDAF Planner" },
              children: [{ id: "t1", component: "Text", props: { text: cleanPrompt } }],
            },
          ],
        },
      },
    };
    setTurns((prev) => [
      ...prev,
      { id: `${env.surface_id}-${nextSeq}`, mode: activeMode, prompt: cleanPrompt, envelope: env },
    ]);
    setPrompt("");
  };

  // Send the Launch request through the one submit path, once the session is ready. `submit`
  // is left out of the deps: it is rebuilt every render, and the ref guard makes this run once
  // whatever the render that reaches "ready".
  useEffect(() => {
    if (!launchTurn || launchSentRef.current || loadState !== "ready" || !csrfToken) return;
    launchSentRef.current = true;
    takeChatHandoff();
    const text = launchPrompt(launchTurn);
    void guard(async () => {
      await submit(text, "plan_coding");
      // Not accepted (no conversation was opened for it): keep the request in the composer
      if (shownRef.current.conversationId === null) setPrompt((current) => current || text);
    });
  }, [launchTurn, loadState, csrfToken]); // eslint-disable-line react-hooks/exhaustive-deps

  const sendSurfaceEvent = async (
    envelope: A2UIEnvelope,
    action: string,
    payload: Record<string, unknown>
  ) => {
    if (!live || !csrfToken) return;
    const reply = await api.conversation.sendSurfaceEvent(envelope, action, payload, csrfToken);
    if (reply.ok) {
      notify(`Executed workspace action: ${action}`);
      if (action === "save_preference_suggestion") await refreshAll();
    } else {
      notify(reply.error, "err");
    }
  };

  const liveTurnOnScreen = liveTurn !== null && isTurnOnScreen(liveTurn, shown);
  const activeSurfaceStreaming = Boolean(
    liveTurn?.surfaceId && turns.some((t) => t.id === liveTurn.surfaceId)
  );

  return {
    mode,
    setMode,
    prompt,
    setPrompt,
    conversations,
    conversationId,
    turns,
    liveTurn,
    liveTurnOnScreen,
    submitting,
    activeSurfaceStreaming,
    turnElapsedSec,
    turnError,
    submit,
    newThread,
    openThread,
    refreshConversations,
    sendSurfaceEvent,
    slice,
  };
}
