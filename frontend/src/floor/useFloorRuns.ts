import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../api/context";
import type { RunsView, RunView } from "../api/types";
import type { CloseChatHandler } from "./OpenChat";
import { readChatFrame } from "./runEvents";
import type { MessageHandler } from "./WorkerBubble";
import type { Session } from "../state/useSession";
import { announcement, bayLabel } from "./runsModel";

/**
 * The runs surface's own state (Floorplan S1, #209). Reads go through the api's view client and
 * writes through the existing `api.runs` write routes (CSRF from the session); nothing here
 * calls the network itself.
 */

/* ---------------------------------------------------------------- Cancel, Try again */

export interface BayActions {
  busyRunId: string | null;
  cancel(run: RunView): void;
  retry(run: RunView): void;
  /**
   * Archive the run's chain (#266); `then` gets the chain's ids once it has left the Floor. An
   * open chat is closed first (#316); if it can't be, nothing is archived and the Floor says why.
   */
  archive(run: RunView, then?: (runIds: string[]) => void): void;
  /** Close the run's open chat (#316): null once the app took it, else why not. */
  closeChat: CloseChatHandler;
  /** Message the run's worker (#317): the message as the backend took it, or why not. */
  message: MessageHandler;
}

/**
 * Cancel and Try again (spec §2.3), then one full refresh so the bay moves where it now
 * belongs. A cancel says nothing on success: the bay moves to Stopped and the live region says
 * it. A retry says that the run is queued, since the new attempt is a new bay.
 */
const BARE_STATUS = /^Request failed \(HTTP \d+\)$/;
const failed = (kind: "cancel" | "retry" | "archive", run: RunView) =>
  `Couldn't ${kind} run ${bayLabel(run.seq)}. Try again.`;
const said = (error: string, fallback: string) => (BARE_STATUS.test(error) ? fallback : error);

/** What an archive says: the chain goes with the run (#266). */
function archivedWords(run: RunView, moved: number): string {
  const n = bayLabel(run.seq);
  const others = moved - 1;
  if (others <= 0) return `Run ${n} is in the Archive.`;
  return `Run ${n} and its ${others === 1 ? "other attempt are" : `${others} other attempts are`} in the Archive.`;
}

export function useBayActions(session: Session): BayActions {
  const { api, csrfToken, notify, refreshAll } = session;
  const [busyRunId, setBusyRunId] = useState<string | null>(null);

  const act = useCallback(
    async (run: RunView, kind: "cancel" | "retry") => {
      setBusyRunId(run.run_id);
      try {
        const reply = kind === "cancel" ? await api.runs.cancel(run.run_id, csrfToken) : await api.runs.retry(run.run_id, csrfToken);
        // The backend's own words when it has them; never a bare "Request failed (HTTP n)"
        if (!reply.ok) return notify(BARE_STATUS.test(reply.error) ? failed(kind, run) : reply.error, "err");
        if (kind === "retry") notify(`Run ${bayLabel(run.seq)} is queued to try again.`);
        await refreshAll();
      } catch {
        notify(failed(kind, run), "err");
      } finally {
        setBusyRunId(null);
      }
    },
    [api, csrfToken, notify, refreshAll]
  );

  /** The close write alone: null once the app took it, else the reason in plain words. */
  const close = useCallback(
    async (run: RunView, stopTurn: boolean): Promise<string | null> => {
      const fallback = `Couldn't close run ${bayLabel(run.seq)}'s chat. Try again.`;
      try {
        const reply = await api.runs.closeChat(run.run_id, csrfToken, stopTurn);
        return reply.ok ? null : said(reply.error, fallback);
      } catch {
        return fallback;
      }
    },
    [api, csrfToken]
  );

  const closeChat = useCallback(
    async (run: RunView, stopTurn: boolean): Promise<string | null> => {
      setBusyRunId(run.run_id);
      try {
        const reason = await close(run, stopTurn);
        if (reason === null) notify(`Closing run ${bayLabel(run.seq)}'s chat. Anything new goes to the PR first.`);
        // Either way the Floor reads the run again: a refusal can mean the chat moved on
        await refreshAll();
        return reason;
      } finally {
        setBusyRunId(null);
      }
    },
    [close, notify, refreshAll]
  );

  const message = useCallback<MessageHandler>(
    async (run, text) => {
      const fallback = `Couldn't send it to run ${bayLabel(run.seq)}'s worker. Try again.`;
      try {
        const reply = await api.runs.messageWorker(run.run_id, text, csrfToken);
        if (!reply.ok) return { ok: false, reason: said(reply.error, fallback) };
        // Read as the stream's frame is: a body that is not a WorkerMessageView is not drawn
        const frame = readChatFrame("worker_message", JSON.stringify(reply.data ?? null));
        return frame?.kind === "worker_message" ? { ok: true, message: frame.message } : { ok: false, reason: fallback };
      } catch {
        return { ok: false, reason: fallback };
      }
    },
    [api, csrfToken]
  );

  const archive = useCallback(
    async (run: RunView, then?: (runIds: string[]) => void) => {
      setBusyRunId(run.run_id);
      try {
        // Archiving an open chat closes it first (#316); the owner already said yes to stopping
        // a reply in progress (`ArchiveAction`)
        const closing = run.chat?.state === "open";
        if (closing) {
          const reason = await close(run, run.chat?.worker_busy === true);
          if (reason !== null) return notify(reason, "err");
        }
        const reply = await api.runs.archive(run.run_id, csrfToken);
        if (!reply.ok) {
          const why = said(reply.error, failed("archive", run));
          if (!closing) return notify(why, "err");
          // The chat did close: say so, and read the run again, so its row stops offering Close
          notify(`Closing run ${bayLabel(run.seq)}'s chat, but it wasn't archived: ${why}`, "err");
          return void (await refreshAll());
        }
        const ids = reply.data?.run_ids ?? run.chain_run_ids ?? [run.run_id];
        notify(archivedWords(run, ids.length));
        await refreshAll();
        then?.(ids);
      } catch {
        notify(failed("archive", run), "err");
      } finally {
        setBusyRunId(null);
      }
    },
    [api, csrfToken, notify, refreshAll, close]
  );

  return {
    busyRunId,
    cancel: useCallback((run: RunView) => void act(run, "cancel"), [act]),
    retry: useCallback((run: RunView) => void act(run, "retry"), [act]),
    archive: useCallback((run: RunView, then?: (runIds: string[]) => void) => void archive(run, then), [archive]),
    closeChat,
    message,
  };
}

/* ---------------------------------------------------------------- the Shipped history */

interface Page {
  runs: RunView[];
  cursor: string | null;
  loading: boolean;
}

export interface ShippedHistory {
  /** The older shipped runs loaded for a scope ("" for every repo, else one repo). */
  older(scope: string): RunView[];
  /** Whether a further page exists; `unknown` answers before the scope's first page loads. */
  hasMore(scope: string, unknown: boolean): boolean;
  loading(scope: string): boolean;
  /** Load the scope's next page. `firstCursor` starts paging after a page already on screen. */
  load(scope: string, firstCursor: string | null): void;
  /** Drop runs from every loaded page: they left the Floor (archived, #266). */
  forget(runIds: readonly string[]): void;
}

/**
 * Shipped is the history (brief #7): the Floor's read holds the newest page, and "Show all"
 * pages back through the contract's opaque `shipped_cursor`, for every repo or for one lane.
 */
export function useShippedHistory(): ShippedHistory {
  const api = useApi();
  const [pages, setPages] = useState<Record<string, Page>>({});
  const pagesRef = useRef(pages);
  pagesRef.current = pages;

  const load = useCallback(
    (scope: string, firstCursor: string | null) => {
      const current = pagesRef.current[scope];
      if (current?.loading || (current && current.cursor === null)) return;
      const cursor = current ? current.cursor : firstCursor;
      setPages((p) => ({ ...p, [scope]: { runs: current?.runs ?? [], cursor, loading: true } }));
      api.views
        .listRuns({ repo: scope || undefined, shippedCursor: cursor ?? undefined })
        .then((view: RunsView) => {
          const shipped = view.runs.filter((r) => r.pr !== null);
          setPages((p) => ({ ...p, [scope]: { runs: [...(p[scope]?.runs ?? []), ...shipped], cursor: view.shipped_cursor, loading: false } }));
        })
        .catch(() =>
          // A failed first page leaves no entry, so the next click starts again from the top
          setPages((p) => {
            const { [scope]: failed, ...rest } = p;
            return current ? { ...rest, [scope]: { runs: failed?.runs ?? [], cursor, loading: false } } : rest;
          })
        );
    },
    [api]
  );

  const forget = useCallback((runIds: readonly string[]) => {
    const gone = new Set(runIds);
    setPages((p) => Object.fromEntries(Object.entries(p).map(([k, v]) => [k, { ...v, runs: v.runs.filter((r) => !gone.has(r.run_id)) }])));
  }, []);

  return {
    older: (scope) => pages[scope]?.runs ?? [],
    hasMore: (scope, unknown) => (pages[scope] ? pages[scope].cursor !== null : unknown),
    loading: (scope) => pages[scope]?.loading ?? false,
    load,
    forget,
  };
}

/* ---------------------------------------------------------------- a focused run off the list */

/**
 * The focused run when it is not one of the rows on screen (a stopped run waiting in Needs you,
 * an old shipped run, a deep link): read on its own with `getRun`, again on every refresh of the
 * Floor (`version`). `missing` when the run is gone; `failed` when it could not be read.
 */
interface FocusedRun {
  run: RunView | null;
  missing: boolean;
  failed: boolean;
}

export function useFocusedRun(runId: string | null, onScreen: boolean, version: unknown): FocusedRun {
  const api = useApi();
  const [state, setState] = useState<({ id: string } & FocusedRun) | null>(null);
  const wanted = runId && !onScreen ? runId : null;

  useEffect(() => {
    if (!wanted) return;
    let live = true;
    api.views
      .getRun(wanted)
      .then((run) => live && setState({ id: wanted, run, missing: false, failed: false }))
      .catch(
        (err: { status?: number }) =>
          live &&
          setState((s) => ({
            id: wanted,
            // A failed re-read keeps the run already on screen
            run: s?.id === wanted ? s.run : null,
            missing: err?.status === 404,
            failed: err?.status !== 404,
          }))
      );
    return () => {
      live = false;
    };
  }, [api, wanted, version]);

  if (!wanted || state?.id !== wanted) return { run: null, missing: false, failed: false };
  return { run: state.run, missing: state.missing, failed: state.failed };
}

/* ---------------------------------------------------------------- the live region */

/**
 * The sentences a polite live region says for what changed since the last read (§4.2: a run
 * added, shipped, stopped or cancelled, a turn to the owner, a link that became real). The first
 * read only learns the runs; a run counts as added only the first time this session sees it.
 */
export function useRunAnnouncer(runs: readonly RunView[] | undefined): string {
  const seen = useRef<Map<string, RunView> | null>(null);
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (!runs) return;
    const before = seen.current;
    const said = before ? runs.map((r) => announcement(before.get(r.run_id) ?? null, r)).filter((m): m is string => m !== null) : [];
    // Every run seen this session, not just the last read: an old shipped run back on the server's
    // page (another left it) is not "added"
    seen.current = new Map([...(before ?? []), ...runs.map((r) => [r.run_id, r] as const)]);
    if (said.length) setMessage(said.join(" "));
  }, [runs]);
  return message;
}
