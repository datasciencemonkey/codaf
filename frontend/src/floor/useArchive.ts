import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type RunView } from "../api/types";
import type { Session } from "../state/useSession";
import { bayLabel } from "./runsModel";

/**
 * The Archive page's state (#266): the archived runs read through `api.views` a page at a time
 * (the contract's opaque `cursor`), and Restore and Delete through the `api.runs` writes (CSRF
 * from the session). A write takes the chain it moved off the page, re-reads the count and
 * refreshes the Floor, so "Archive · N" and the bays agree. Every refusal is shown in the
 * backend's own words, on the row it is about (the page can be long; the Floor's notice is at
 * its top). One write at a time: every row waits while one is in flight.
 */

export interface ArchiveChain {
  /** The chain's newest attempt here: its bay number and the run the writes name. */
  run: RunView;
  /** Every run of the chain (`chain_run_ids`), loaded or not. */
  attempts: number;
}

export interface ArchiveState {
  chains: ArchiveChain[];
  /** Archived runs (not chains), as the Floor's "Archive · N" counts them; null until read. */
  total: number | null;
  loading: boolean;
  /** Why the first page could not be read; null once it was. */
  error: string | null;
  hasMore: boolean;
  loadingMore: boolean;
  /** Older runs could not be read: said beside "Show older". */
  moreFailed: boolean;
  /** The run a write is in flight for. */
  busyRunId: string | null;
  /** Why the last Restore or Delete of a chain did not happen, on that chain's row. */
  problem: { runId: string; text: string } | null;
  reload(): void;
  more(): void;
  /** Resolves true once the chain has left the page. */
  restore(run: RunView): Promise<boolean>;
  remove(run: RunView): Promise<boolean>;
}

interface Pages {
  runs: RunView[];
  total: number;
  cursor: string | null;
}

const BARE_STATUS = /^Request failed \(HTTP \d+\)$/;
const UNREAD = "Couldn't load the archive.";

/** Archived runs grouped into their chains, newest first; the key is the chain's first run. */
export function chainsOf(runs: readonly RunView[]): ArchiveChain[] {
  const byKey = new Map<string, ArchiveChain>();
  for (const run of runs) {
    const key = run.chain_run_ids?.[0] ?? run.run_id;
    if (!byKey.has(key)) byKey.set(key, { run, attempts: run.chain_run_ids?.length ?? 1 });
  }
  return [...byKey.values()];
}

/** "Run 09", or "Run 09 and its other attempt" / "… and its 2 other attempts", then the verb. */
export function chainWords(run: RunView, attempts: number, verb: string): string {
  const n = bayLabel(run.seq);
  const others = attempts - 1;
  if (others <= 0) return `Run ${n} ${verb.replace("{is}", "is")}`;
  const which = others === 1 ? "its other attempt" : `its ${others} other attempts`;
  return `Run ${n} and ${which} ${verb.replace("{is}", "are")}`;
}

export function useArchive(session: Session): ArchiveState {
  const { api, csrfToken, notify, refreshAll } = session;
  const [pages, setPages] = useState<Pages | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreFailed, setMoreFailed] = useState(false);
  const [busyRunId, setBusyRunId] = useState<string | null>(null);
  const [problem, setProblem] = useState<{ runId: string; text: string } | null>(null);
  // Runs a write took off this page: an older page in flight meanwhile must not bring them back
  const gone = useRef(new Set<string>());
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const reload = useCallback(() => {
    setError(null);
    api.views
      .listArchivedRuns()
      .then((v) => live.current && setPages({ runs: v.runs, total: v.total, cursor: v.cursor }))
      .catch((err: unknown) => live.current && setError(err instanceof ApiError ? err.message : UNREAD));
  }, [api]);
  useEffect(reload, [reload]);

  const more = useCallback(() => {
    const cursor = pages?.cursor;
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    setMoreFailed(false);
    api.views
      .listArchivedRuns({ cursor })
      .then((v) => {
        if (!live.current) return;
        setPages((p) => {
          const seen = new Set(p?.runs.map((r) => r.run_id));
          const fresh = v.runs.filter((r) => !seen.has(r.run_id) && !gone.current.has(r.run_id));
          return { runs: [...(p?.runs ?? []), ...fresh], total: p?.total ?? v.total, cursor: v.cursor };
        });
      })
      .catch(() => live.current && setMoreFailed(true))
      .finally(() => live.current && setLoadingMore(false));
  }, [api, pages?.cursor, loadingMore]);

  // A page emptied by writes while older runs remain reads the next one, never "Nothing is archived"
  useEffect(() => {
    if (pages && pages.runs.length === 0 && pages.cursor && !loadingMore && !moreFailed) more();
  }, [pages, loadingMore, moreFailed, more]);

  const act = useCallback(
    async (run: RunView, kind: "restore" | "delete"): Promise<boolean> => {
      const attempts = run.chain_run_ids?.length ?? 1;
      const failed = `Couldn't ${kind} run ${bayLabel(run.seq)}. Try again.`;
      const refused = (text: string) => live.current && setProblem({ runId: run.run_id, text });
      const leave = (ids: readonly string[]) => {
        for (const id of ids) gone.current.add(id);
        setPages((p) => p && { ...p, runs: p.runs.filter((r) => !gone.current.has(r.run_id)) });
        // The count is the backend's: a chain can hold an attempt that is not archived
        api.views
          .listArchivedRuns()
          .then((v) => live.current && setPages((p) => p && { ...p, total: v.total }))
          .catch(() => {});
      };
      setBusyRunId(run.run_id);
      setProblem(null);
      try {
        const reply = kind === "restore" ? await api.runs.restore(run.run_id, csrfToken) : await api.runs.remove(run.run_id, csrfToken);
        if (!reply.ok && reply.status === 404) {
          // Gone already (another tab): take it off the page rather than leave a dead row
          leave(run.chain_run_ids ?? [run.run_id]);
          notify(`Run ${bayLabel(run.seq)} isn't in the Archive any more.`);
          return true;
        }
        if (!reply.ok) {
          refused(BARE_STATUS.test(reply.error) ? failed : reply.error);
          return false;
        }
        leave(reply.data?.run_ids ?? run.chain_run_ids ?? [run.run_id]);
        notify(
          kind === "restore"
            ? chainWords(run, attempts, "{is} back on the Floor.")
            : attempts > 1
              ? chainWords(run, attempts, "{is} deleted.")
              : `Run ${bayLabel(run.seq)} and its history are deleted.`
        );
        await refreshAll();
        return true;
      } catch {
        refused(failed);
        return false;
      } finally {
        if (live.current) setBusyRunId(null);
      }
    },
    [api, csrfToken, notify, refreshAll]
  );

  return {
    chains: chainsOf(pages?.runs ?? []),
    total: pages?.total ?? null,
    loading: pages === null && error === null,
    error,
    hasMore: Boolean(pages?.cursor),
    loadingMore,
    moreFailed,
    busyRunId,
    problem,
    reload,
    more,
    restore: useCallback((run: RunView) => act(run, "restore"), [act]),
    remove: useCallback((run: RunView) => act(run, "delete"), [act]),
  };
}
