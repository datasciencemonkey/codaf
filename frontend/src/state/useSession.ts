import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { PartyFactApi } from "../api/client";
import { useApi } from "../api/context";
import { mutatingHeaders as headersFor } from "../api/http";
import { useLiveRefresh } from "../hooks/useLiveRefresh";

export type LoadState = "loading" | "ready" | "error";

export type NoticeTone = "ok" | "warn" | "err";

/** The one notice on screen: an action's outcome, in words. */
export interface Notice {
  text: string;
  tone: NoticeTone;
}

/** Applies what a slice read. Every slice's commit of one refresh runs in the same tick. */
export type Commit = () => void;

/**
 * One slice of live state (runs, attention, connections, …): how it reads, and how it commits.
 * `load` never rejects on a failed read: it skips what it could not read. `poll` (the pinned-tab
 * refresh) rejects on a network error or a 5xx, so the session shows "Reconnecting…" and backs
 * off instead of an error page (#96).
 */
export interface LiveSlice {
  load(): Promise<Commit>;
  poll?(): Promise<Commit>;
}

/**
 * The slices a refresh reads: a fixed list, or one that depends on the server's edition (#378).
 * A list that depends on it waits for the first `/api/me`, so the validation app never asks for a
 * route it does not have.
 */
export type SliceSource = readonly LiveSlice[] | ((developerMode: boolean) => readonly LiveSlice[]);

/**
 * The owner's session (#201): `/api/me` (CSRF, dev mode, owner, host), the load state, the one
 * notice on screen, and the full refresh every write ends with. Every state hook takes it.
 *
 * In fixture mode (`live: false`) nothing is requested and writes are local no-ops.
 */
export interface Session {
  api: PartyFactApi;
  live: boolean;
  loadState: LoadState;
  loadError: string | null;
  refreshing: boolean;
  csrfToken: string;
  devMode: boolean;
  /** What `/api/me` says about developer mode (#373); null until it has answered. */
  developerMode: boolean | null;
  ownerUser: string;
  workspaceHost: string;
  /** The JSON + CSRF headers, for the one control that still posts on its own (secure code). */
  mutatingHeaders(): Record<string, string>;
  notice: Notice | null;
  /** Show a notice for 6.5 s. */
  notify(text: string, tone?: NoticeTone): void;
  dismissNotice(): void;
  /** Run an action; a thrown error becomes an "err" notice. */
  guard(fn: () => Promise<void>): Promise<void>;
  /** Re-read `/api/me` and every bound slice, then commit them together. */
  refreshAll(): Promise<void>;
  /** The pinned-tab poll over every slice that polls (`useLivePoll` runs it). */
  poll(signal: AbortSignal): Promise<void>;
  /** The slices `useLiveSync` binds; read when a refresh starts. */
  readonly slices: { current: SliceSource };
}

export function useSession({
  live,
  workspaceHost: initialHost = "localhost",
}: {
  live: boolean;
  workspaceHost?: string;
}): Session {
  const api = useApi();
  const [loadState, setLoadState] = useState<LoadState>(live ? "loading" : "ready");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [csrfToken, setCsrfToken] = useState("");
  const [devMode, setDevMode] = useState(true);
  const [developerMode, setDeveloperMode] = useState<boolean | null>(null);
  // The same answer, for a refresh to read without being made again when it changes
  const edition = useRef<boolean | null>(null);
  const [ownerUser, setOwnerUser] = useState("owner");
  const [workspaceHost, setWorkspaceHost] = useState(initialHost);
  const [notice, setNotice] = useState<Notice | null>(null);
  const noticeTimer = useRef<number | null>(null);
  const slices = useRef<SliceSource>([]);
  // Bumped by every full refresh so a slower background poll never overwrites newer state
  const generation = useRef(0);

  const notify = useCallback((text: string, tone: NoticeTone = "ok") => {
    setNotice({ text, tone });
    if (noticeTimer.current !== null) window.clearTimeout(noticeTimer.current);
    noticeTimer.current = window.setTimeout(() => setNotice(null), 6500);
  }, []);
  const dismissNotice = useCallback(() => setNotice(null), []);

  const guard = useCallback(
    async (fn: () => Promise<void>) => {
      try {
        await fn();
      } catch (err) {
        notify(err instanceof Error ? err.message : "Action failed", "err");
      }
    },
    [notify]
  );

  const refreshAll = useCallback(async () => {
    generation.current += 1;
    setRefreshing(true);
    try {
      const source = slices.current;
      const asked = api.session.me();
      const load = (list: readonly LiveSlice[]) => Promise.allSettled(list.map((s) => s.load()));
      let loading: ReturnType<typeof load>;
      if (typeof source !== "function") loading = load(source);
      else if (edition.current !== null) loading = load(source(edition.current));
      else loading = asked.then((me) => load(me.ok && me.data ? source(me.data.developerMode) : []), () => []);
      const [[meOutcome], loaded] = await Promise.all([Promise.allSettled([asked]), loading]);
      if (meOutcome.status !== "fulfilled") {
        throw meOutcome.reason instanceof Error
          ? meOutcome.reason
          : new Error("Unable to reach /api/me");
      }
      const me = meOutcome.value;
      if (!me.ok) throw new Error(me.error);
      if (me.data) {
        setCsrfToken(me.data.csrfToken);
        setDevMode(me.data.devMode);
        edition.current = me.data.developerMode;
        setDeveloperMode(me.data.developerMode);
        if (me.data.ownerUser) setOwnerUser(me.data.ownerUser);
        if (me.data.appHost) setWorkspaceHost(me.data.appHost);
      }
      for (const commit of loaded) {
        if (commit.status === "fulfilled") commit.value();
      }
      setLoadError(null);
      setLoadState("ready");
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Unable to reach PartyFact backend");
      setLoadState("error");
    } finally {
      setRefreshing(false);
    }
  }, [api]);

  const poll = useCallback(async (signal: AbortSignal) => {
    const gen = generation.current;
    const source = slices.current;
    const list = typeof source === "function" ? source(edition.current === true) : source;
    const commits = await Promise.all(list.flatMap((s) => (s.poll ? [s.poll()] : [])));
    if (signal.aborted || gen !== generation.current) return;
    for (const commit of commits) commit();
  }, []);

  const mutatingHeaders = useCallback(() => headersFor(csrfToken), [csrfToken]);

  return useMemo(
    () => ({
      api,
      live,
      loadState,
      loadError,
      refreshing,
      csrfToken,
      devMode,
      developerMode,
      ownerUser,
      workspaceHost,
      mutatingHeaders,
      notice,
      notify,
      dismissNotice,
      guard,
      refreshAll,
      poll,
      slices,
    }),
    [
      api,
      live,
      loadState,
      loadError,
      refreshing,
      csrfToken,
      devMode,
      developerMode,
      ownerUser,
      workspaceHost,
      mutatingHeaders,
      notice,
      notify,
      dismissNotice,
      guard,
      refreshAll,
      poll,
    ]
  );
}

/**
 * Binds the slices to the session and loads them once on mount (live only), then keeps them fresh
 * (`useLivePoll`). Call it once, after every state hook. `timed: false` keeps the first load and
 * every write's refresh, and never polls: the shell's own (the validation view asks for nothing on
 * a timer, #378, and the developer view polls for itself, #394).
 */
export function useLiveSync(session: Session, slices: SliceSource, { timed = true }: { timed?: boolean } = {}): void {
  useLayoutEffect(() => {
    session.slices.current = slices;
  });
  const { live, refreshAll } = session;
  useEffect(() => {
    if (live) void refreshAll();
  }, [live, refreshAll]);
  useLivePoll(session, { timed });
}

/** The 15 s pinned-tab poll over the session's slices, once its first load is in. */
export function useLivePoll(
  session: Session,
  { pollWhileHidden = false, timed = true }: { pollWhileHidden?: boolean; timed?: boolean } = {}
): { reconnecting: boolean } {
  return useLiveRefresh(session.poll, {
    intervalMs: 15_000,
    enabled: session.live && timed && session.loadState === "ready",
    pollWhileHidden,
  });
}
