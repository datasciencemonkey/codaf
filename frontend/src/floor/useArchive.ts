import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type RunView } from "../api/types";
import type { Session } from "../state/useSession";
import { bayLabel } from "./runsModel";

/**
 * The Archive page's state (#266): the archived runs read through `api.views` a page at a time
 * (the contract's opaque `cursor`), and Restore and Delete through the `api.runs` writes (CSRF
 * from the session). A write removes the chain it moved from the page and refreshes the Floor,
 * so "Archive · N" and the bays agree. Every refusal is shown in the backend's own words.
 */

export interface ArchiveChain {
  /** The chain's newest attempt here: its bay number and the run the writes name. */
  run: RunView;
  /** Every run of the chain (`chain_run_ids`), loaded or not. */
  attempts: number;
}

export interface ArchiveState {
  chains: ArchiveChain[];
  /** Archived runs (not chains), as the Floor's "Archive · N" counts them. */
  total: number;
  loading: boolean;
  /** Why the first page could not be read; null once it was. */
  error: string | null;
  hasMore: boolean;
  loadingMore: boolean;
  busyRunId: string | null;
  reload(): void;
  more(): void;
  restore(run: RunView): void;
  remove(run: RunView): void;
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

export function useArchive(session: Session): ArchiveState {
  const { api, csrfToken, notify, refreshAll } = session;
  const [pages, setPages] = useState<Pages | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [busyRunId, setBusyRunId] = useState<string | null>(null);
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
    api.views
      .listArchivedRuns({ cursor })
      .then((v) => {
        if (!live.current) return;
        setPages((p) => {
          const seen = new Set(p?.runs.map((r) => r.run_id));
          return { runs: [...(p?.runs ?? []), ...v.runs.filter((r) => !seen.has(r.run_id))], total: v.total, cursor: v.cursor };
        });
      })
      .catch(() => live.current && notify("Couldn't load older archived runs. Try again.", "err"))
      .finally(() => live.current && setLoadingMore(false));
  }, [api, notify, pages?.cursor, loadingMore]);

  const act = useCallback(
    async (run: RunView, kind: "restore" | "delete") => {
      const n = bayLabel(run.seq);
      const failed = `Couldn't ${kind} run ${n}. Try again.`;
      setBusyRunId(run.run_id);
      try {
        const reply = kind === "restore" ? await api.runs.restore(run.run_id, csrfToken) : await api.runs.remove(run.run_id, csrfToken);
        if (!reply.ok) return notify(BARE_STATUS.test(reply.error) ? failed : reply.error, "err");
        const gone = new Set(reply.data?.run_ids ?? run.chain_run_ids ?? [run.run_id]);
        setPages((p) => p && { ...p, runs: p.runs.filter((r) => !gone.has(r.run_id)), total: Math.max(0, p.total - gone.size) });
        notify(kind === "restore" ? `Run ${n} is back on the Floor.` : `Run ${n} and its history are deleted.`);
        await refreshAll();
      } catch {
        notify(failed, "err");
      } finally {
        if (live.current) setBusyRunId(null);
      }
    },
    [api, csrfToken, notify, refreshAll]
  );

  return {
    chains: chainsOf(pages?.runs ?? []),
    total: pages?.total ?? 0,
    loading: pages === null && error === null,
    error,
    hasMore: Boolean(pages?.cursor),
    loadingMore,
    busyRunId,
    reload,
    more,
    restore: useCallback((run: RunView) => void act(run, "restore"), [act]),
    remove: useCallback((run: RunView) => void act(run, "delete"), [act]),
  };
}
