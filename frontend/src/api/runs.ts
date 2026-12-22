import { enc, errorDetail, listOf, record, type Http, type Read, type Reply } from "./http";
import type {
  CloseRunReply,
  FactorySummary,
  NewFactoryInput,
  RetryResult,
  RunArchiveReply,
  RunDeleteReply,
  RunSummary,
  SyncResult,
  WorkerMessageView,
  WorkerStatus,
} from "./types";

/** Runs, the factories they belong to today, and the worker that picks them up. */
export interface RunsApi {
  list(): Promise<Read<RunSummary[]>>;
  cancel(runId: string, csrf: string): Promise<Reply<unknown>>;
  retry(runId: string, csrf: string): Promise<Reply<RetryResult>>;
  /** Archive a finished run with its whole attempt chain (#266); a 409 says why not. */
  archive(runId: string, csrf: string): Promise<Reply<RunArchiveReply>>;
  /** Put an archived chain back on the Floor (#266). */
  restore(runId: string, csrf: string): Promise<Reply<RunArchiveReply>>;
  /** Delete an archived chain's PartyFact rows for good (#266); the PR and Omni transcript stay. */
  remove(runId: string, csrf: string): Promise<Reply<RunDeleteReply>>;
  /**
   * Close the run's open chat (#312): the final push, then its worker stops. `stopTurn` is the
   * owner's yes while the worker is mid-reply; without it that close answers 409.
   */
  closeChat(runId: string, csrf: string, stopTurn?: boolean): Promise<Reply<CloseRunReply>>;
  /** Post the owner's message to the run's own Omni session (#312). */
  messageWorker(runId: string, text: string, csrf: string): Promise<Reply<WorkerMessageView>>;
  /** Answer an `awaiting_input` question. */
  answer(runId: string, answer: string, csrf: string): Promise<Reply<unknown>>;
  /** Allow a blocked call for the next attempt (#191); the hash is the browser's own. */
  approveBlockedCall(
    runId: string,
    requestId: number,
    commandSha256: string,
    csrf: string
  ): Promise<Reply<unknown>>;
  rejectBlockedCall(runId: string, requestId: number, note: string, csrf: string): Promise<Reply<unknown>>;
  /**
   * Dismiss a run's flagged content (#220), bound to the results event the card showed
   * (`ApprovalFlag.results_event_id`): a newer one answers 409.
   */
  dismissFlags(runId: string, resultsEventId: number, csrf: string): Promise<Reply<unknown>>;
  /** The live `run_event` stream, or null where the browser has no EventSource. */
  openStream(runId: string): EventSource | null;
  /** The whole stream as text: the fallback when there is no EventSource. */
  readTranscript(runId: string): Promise<Reply<string>>;

  listFactories(): Promise<Read<FactorySummary[]>>;
  createFactory(input: NewFactoryInput, csrf: string): Promise<Reply<unknown>>;
  /** Pull the factory repo's open issues into the Attention Queue. */
  syncFactory(factoryId: string, csrf: string): Promise<Reply<SyncResult>>;

  workerStatus(): Promise<Read<WorkerStatus>>;
  setWorkerPaused(paused: boolean, csrf: string): Promise<Reply<{ paused: boolean }>>;
}

export function parseWorkerStatus(body: unknown): WorkerStatus {
  const b = record(body) ?? {};
  return {
    paused: typeof b.paused === "boolean" ? b.paused : null,
    online: typeof b.online === "boolean" ? b.online : null,
    heartbeatAgeSeconds: typeof b.heartbeat_age_seconds === "number" ? b.heartbeat_age_seconds : null,
  };
}

const runPath = (runId: string) => `/api/runs/${enc(runId)}`;

export function createRunsApi(http: Http): RunsApi {
  return {
    list: () => http.read("/api/runs", (b) => listOf<RunSummary>(b, "runs")),
    cancel: (runId, csrf) => http.write("POST", `${runPath(runId)}/cancel`, csrf),
    retry: (runId, csrf) => http.write<RetryResult>("POST", `${runPath(runId)}/retry`, csrf),
    archive: (runId, csrf) => http.write<RunArchiveReply>("POST", `${runPath(runId)}/archive`, csrf),
    restore: (runId, csrf) => http.write<RunArchiveReply>("POST", `${runPath(runId)}/restore`, csrf),
    remove: (runId, csrf) => http.write<RunDeleteReply>("DELETE", runPath(runId), csrf),
    closeChat: (runId, csrf, stopTurn = false) =>
      http.write<CloseRunReply>("POST", `${runPath(runId)}/close`, csrf, stopTurn ? { stop_turn: true } : undefined),
    messageWorker: (runId, text, csrf) => http.write<WorkerMessageView>("POST", `${runPath(runId)}/messages`, csrf, { text }),
    answer: (runId, answer, csrf) => http.write("POST", `${runPath(runId)}/input`, csrf, { answer }),
    approveBlockedCall: (runId, requestId, commandSha256, csrf) =>
      http.write("POST", `${runPath(runId)}/approvals/${requestId}/approve`, csrf, {
        expected_command_sha256: commandSha256,
      }),
    rejectBlockedCall: (runId, requestId, note, csrf) =>
      http.write("POST", `${runPath(runId)}/approvals/${requestId}/reject`, csrf, { note }),
    dismissFlags: (runId, resultsEventId, csrf) =>
      http.write("POST", `${runPath(runId)}/flags/dismiss`, csrf, { results_event_id: resultsEventId }),
    openStream: (runId) => http.stream(`${runPath(runId)}/stream`),
    async readTranscript(runId) {
      const resp = await http.transport.fetch(`${runPath(runId)}/stream`);
      if (!resp.ok) return { ok: false, status: resp.status, error: await errorDetail(resp) };
      return { ok: true, status: resp.status, data: await resp.text() };
    },

    listFactories: () => http.read("/api/factories", (b) => listOf<FactorySummary>(b, "factories")),
    createFactory: (input, csrf) =>
      http.write("POST", "/api/factories", csrf, {
        factory_id: input.factory_id,
        team_id: "default",
        name: input.name,
        config: {
          intent: input.intent,
          repo: input.repo,
          default_branch: "main",
          skills: ["superpowers"],
          execution_target: input.execution_target,
        },
      }),
    syncFactory: (factoryId, csrf) =>
      http.write<SyncResult>("POST", `/api/github/factories/${enc(factoryId)}/sync`, csrf),

    workerStatus: () => http.read("/api/worker/status", parseWorkerStatus),
    setWorkerPaused: (paused, csrf) =>
      http.write("POST", paused ? "/api/worker/pause" : "/api/worker/resume", csrf, undefined, (b) => ({
        paused: Boolean(record(b)?.paused),
      })),
  };
}
