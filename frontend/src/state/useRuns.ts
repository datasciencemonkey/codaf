import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { RunTranscript } from "../components/RunsPanel";
import { parseSseTranscript, readEndState } from "../components/RunsPanel";
import type { Read } from "../api/http";
import type { FactorySummary, NewFactoryInput, RunSummary, WorkerStatus } from "../api/types";
import { failOn5xx, type LiveSlice, type Session } from "./useSession";
import { queuedRunNotice, syncedIssuesNotice, type WorkerTruth } from "./workerTruth";

/**
 * Runs, today's factories (one per repo), the worker that picks runs up, and the one run
 * stream on screen (#201). Both the workstation and the Floor read runs through this hook.
 */
export interface RunsState {
  runs: RunSummary[];
  factories: FactorySummary[];
  /** The factory the chat and the palette act on; the first one loaded until chosen. */
  selectedFactoryId: string;
  selectFactory(factoryId: string): void;
  worker: WorkerTruth;
  /** The attention list reports the pause flag too; the worker status read wins after it. */
  setPaused(paused: boolean): void;
  togglePause(): Promise<void>;
  /** True after a full refresh whose `/api/runs` read failed (the Floor's "Can't reach"). */
  readFailed: boolean;
  transcript: RunTranscript | null;
  /** Follow a run's `run_event` stream live (or read it once where there is no EventSource). */
  streamRun(runId: string): Promise<void>;
  hideTranscript(): void;
  cancel(runId: string): Promise<void>;
  retry(runId: string): Promise<void>;
  /** Register a factory; true once accepted (the caller resets its form, then refreshes). */
  createFactory(input: NewFactoryInput): Promise<boolean>;
  /** Pull a factory's open GitHub issues into the Attention Queue. */
  syncFactory(factory: FactorySummary): Promise<void>;
  syncingFactoryId: string | null;
  slice: LiveSlice;
}

const ok = <T,>(r: PromiseSettledResult<Read<T>>): T | null =>
  r.status === "fulfilled" ? r.value.data : null;

export function useRuns(session: Session): RunsState {
  const { api, live, csrfToken, notify, refreshAll } = session;
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [factories, setFactories] = useState<FactorySummary[]>([]);
  const [selectedFactoryId, setSelectedFactoryId] = useState("");
  const [paused, setPaused] = useState(false);
  const [workerOnline, setWorkerOnline] = useState<boolean | null>(null);
  const [heartbeatAgeSeconds, setHeartbeatAgeSeconds] = useState<number | null>(null);
  const [readFailed, setReadFailed] = useState(false);
  const [transcript, setTranscript] = useState<RunTranscript | null>(null);
  const [syncingFactoryId, setSyncingFactoryId] = useState<string | null>(null);
  const streamRef = useRef<EventSource | null>(null);

  const worker = useMemo<WorkerTruth>(
    () => ({ paused, online: workerOnline, heartbeatAgeSeconds }),
    [paused, workerOnline, heartbeatAgeSeconds]
  );

  useEffect(() => () => streamRef.current?.close(), []);

  // One reading of /api/worker/status for the pill and launch notices (#107)
  const applyWorker = useCallback((ws: WorkerStatus) => {
    if (ws.paused !== null) setPaused(ws.paused);
    setWorkerOnline(ws.online);
    setHeartbeatAgeSeconds(ws.heartbeatAgeSeconds);
  }, []);

  const slice = useMemo<LiveSlice>(
    () => ({
      async load() {
        const [fac, run, ws] = await Promise.allSettled([
          api.runs.listFactories(),
          api.runs.list(),
          api.runs.workerStatus(),
        ]);
        return () => {
          const wsData = ok(ws);
          if (wsData) applyWorker(wsData);
          const list = ok(fac);
          if (list) {
            setFactories(list);
            if (list.length > 0) setSelectedFactoryId((cur) => cur || list[0].factory_id);
          }
          const runList = ok(run);
          if (runList) setRuns(runList);
          setReadFailed(runList === null);
        };
      },
      async poll() {
        const [run, ws] = await Promise.all([api.runs.list(), api.runs.workerStatus()]);
        failOn5xx(run, ws);
        return () => {
          if (run.data) setRuns(run.data);
          if (ws.data) applyWorker(ws.data);
        };
      },
    }),
    [api, applyWorker]
  );

  const togglePause = useCallback(async () => {
    const nextPaused = !paused;
    if (live && csrfToken) {
      const reply = await api.runs.setWorkerPaused(nextPaused, csrfToken);
      if (reply.ok) {
        const now = Boolean(reply.data?.paused);
        setPaused(now);
        notify(now ? "Worker paused" : "Worker resumed");
        return;
      }
      notify(reply.error, "err");
      return;
    }
    setPaused(nextPaused);
  }, [paused, live, csrfToken, api, notify]);

  const streamRun = useCallback(
    async (runId: string) => {
      if (!live) return;
      streamRef.current?.close();
      streamRef.current = null;
      setTranscript({ runId, lines: [], live: true });
      const settle = (endState: string | null) =>
        setTranscript((prev) =>
          prev && prev.runId === runId ? { ...prev, live: false, endState } : prev
        );

      const es = api.runs.openStream(runId);
      if (es) {
        streamRef.current = es;
        es.addEventListener("run_event", (ev) => {
          const data = String((ev as MessageEvent).data ?? "");
          setTranscript((prev) =>
            prev && prev.runId === runId ? { ...prev, lines: [...prev.lines, data] } : prev
          );
        });
        // `event: end` carries the final run state; close before the browser auto-reconnects
        es.addEventListener("end", (ev) => {
          es.close();
          if (streamRef.current === es) streamRef.current = null;
          settle(readEndState(String((ev as MessageEvent).data ?? "")));
        });
        es.onerror = () => {
          es.close();
          if (streamRef.current === es) streamRef.current = null;
          settle(null);
        };
        return;
      }

      try {
        const reply = await api.runs.readTranscript(runId);
        if (reply.ok) {
          const { lines, endState } = parseSseTranscript(reply.data ?? "");
          setTranscript((prev) =>
            prev && prev.runId === runId ? { runId, lines, live: false, endState } : prev
          );
        } else {
          settle(null);
          notify(reply.error, "err");
        }
      } catch (err) {
        settle(null);
        throw err;
      }
    },
    [live, api, notify]
  );

  const hideTranscript = useCallback(() => {
    streamRef.current?.close();
    streamRef.current = null;
    setTranscript(null);
  }, []);

  const cancel = useCallback(
    async (runId: string) => {
      if (!live || !csrfToken) return;
      const reply = await api.runs.cancel(runId, csrfToken);
      if (reply.ok) {
        notify(`Cancelled run ${runId}`);
        await refreshAll();
      } else {
        notify(reply.error, "err");
      }
    },
    [live, csrfToken, api, notify, refreshAll]
  );

  const retry = useCallback(
    async (runId: string) => {
      if (!live || !csrfToken) return;
      const reply = await api.runs.retry(runId, csrfToken);
      if (reply.ok) {
        const data = reply.data;
        const notice = queuedRunNotice(
          `Queued retry ${data?.run_id} (attempt ${data?.attempt})`,
          worker
        );
        notify(notice.text, notice.tone);
        await refreshAll();
      } else {
        notify(reply.error, "err");
      }
    },
    [live, csrfToken, api, notify, refreshAll, worker]
  );

  const createFactory = useCallback(
    async (input: NewFactoryInput) => {
      if (!live || !csrfToken) return false;
      const clean = {
        ...input,
        factory_id: input.factory_id.trim(),
        name: input.name.trim(),
        repo: input.repo.trim(),
        intent: input.intent.trim(),
      };
      const reply = await api.runs.createFactory(clean, csrfToken);
      if (!reply.ok) {
        notify(reply.error, "err");
        return false;
      }
      notify(`Created factory ${clean.factory_id}`);
      return true;
    },
    [live, csrfToken, api, notify]
  );

  // A callback (not a fresh closure per render) because the ⌘K palette's memoized commands call it
  const syncFactory = useCallback(
    async (factory: FactorySummary) => {
      if (!live || !csrfToken) return;
      setSyncingFactoryId(factory.factory_id);
      try {
        const reply = await api.runs.syncFactory(factory.factory_id, csrfToken);
        if (!reply.ok) {
          notify(reply.error, "err");
          return;
        }
        const data = reply.data ?? {};
        notify(
          syncedIssuesNotice(
            Number(data.synced ?? 0),
            Number(data.needs_approval ?? 0),
            data.repo ?? factory.config.repo
          )
        );
        await refreshAll();
      } finally {
        setSyncingFactoryId(null);
      }
    },
    [live, csrfToken, api, notify, refreshAll]
  );

  return {
    runs,
    factories,
    selectedFactoryId,
    selectFactory: setSelectedFactoryId,
    worker,
    setPaused,
    togglePause,
    readFailed,
    transcript,
    streamRun,
    hideTranscript,
    cancel,
    retry,
    createFactory,
    syncFactory,
    syncingFactoryId,
    slice,
  };
}
