import { enc, record, type Http } from "./http";
import type { components } from "./schema";

/**
 * The Floorplan contract (#198, Floorplan spec §7.1–7.2): the read-only view routes, typed
 * from `schema.ts`, which `npm run api:gen` generates from `shared/openapi.json`. The Floor reads
 * only these; the old workstation keeps its legacy routes. Writes still go through the legacy
 * write routes in `runs.ts`, `attention.ts`, `connections.ts` and `skills.ts` until the contract
 * grows its own.
 */
type Schemas = components["schemas"];

export type RunsView = Schemas["RunsView"];
/** `GET /api/floor/archive` (#266): the archived runs, newest bay first, paged by `cursor`. */
export type ArchivedRunsView = Schemas["ArchivedRunsView"];
/** The archive and restore writes' reply: the attempt chain they moved, oldest first. */
export type RunArchiveReply = Schemas["RunArchiveReply"];
/** The delete write's reply: the chain deleted for good. */
export type RunDeleteReply = Schemas["RunDeleteReply"];
/** `GET /api/floor/stats` (#312, #320): the status chart's numbers, for the Floor and each repo. */
export type FloorStatsView = Schemas["FloorStatsView"];
export type RepoFloorStats = Schemas["RepoFloorStats"];
export type RunView = Schemas["RunView"];
export type RepoSummary = Schemas["RepoSummary"];
export type RunState = RunView["state"];
export type RunStage = RunView["stage"];
export type EvidencePackView = Schemas["EvidencePackView"];
export type ApprovalView = Schemas["ApprovalView"];
export type ConnectionsView = Schemas["ConnectionsView"];
export type DeviceFlowView = Schemas["DeviceFlowView"];
export type AgentView = Schemas["AgentView"];
export type SkillView = Schemas["SkillView"];
export type SkillAdditionView = Schemas["SkillAdditionView"];
export type PreferenceView = Schemas["PreferenceView"];
export type WorkerView = Schemas["WorkerView"];
export type ConversationView = Schemas["ConversationView"];
/** `GET /api/conversation/earlier` (#303): the conversations New conversation replaced, read-only. */
export type EarlierConversationsView = Schemas["EarlierConversationsView"];
export type EarlierConversationView = Schemas["EarlierConversationView"];
export type TurnView = Schemas["TurnView"];
/**
 * A run's worker chat (#312): open from the end of its first task until the owner closes it.
 * `updates` are the PR's update summaries; the four frames ride the run stream.
 */
export type ChatView = Schemas["ChatView"];
export type UpdateSummary = Schemas["UpdateSummary"];
export type UpdateMatter = Schemas["UpdateMatter"];
export type WorkerMessageView = Schemas["WorkerMessageView"];
export type WorkerReplyView = Schemas["WorkerReplyView"];
export type PullRequestLink = Schemas["PullRequestLink"];
/** `POST /api/runs/{id}/close`'s reply: the chat after the close. */
export type CloseRunReply = Schemas["CloseRunReply"];
export type PrUpdatedView = Schemas["PrUpdatedView"];
/** `POST /api/runs/{id}/terminal/control`'s reply (#350): a single-use ticket for one terminal socket. */
export type TerminalTicketReply = Schemas["TerminalTicketReply"];
export type ChatClosedView = Schemas["ChatClosedView"];
/** A run stream's frames (`GET /api/floor/runs/{id}/stream`, #220): `run_event` and `run_end`. */
export type RunEventView = Schemas["RunEventView"];
export type RunEndView = Schemas["RunEndView"];

/** Every view read rejects with this one error; `message` is plain words the UI can show. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly code: string | null = null,
    /** Only with `cannot_send` (#402): everything that keeps a package from being sent. */
    readonly stops: readonly string[] = []
  ) {
    super(message);
    this.name = "ApiError";
  }

  /** A network error or a 5xx: the live poll backs off and shows "Reconnecting…". */
  get transient(): boolean {
    return this.status === 0 || this.status >= 500;
  }
}

export interface ViewsApi {
  /** `GET /api/floor`: every unfinished run plus the newest page of Shipped. */
  listRuns(q?: { repo?: string; shippedCursor?: string }): Promise<RunsView>;
  /**
   * `GET /api/floor/stats` (#312): the status chart's numbers. `utcOffsetMinutes` is the clock
   * the days are on, minutes east of UTC (a browser's `-new Date().getTimezoneOffset()`).
   */
  getFloorStats(q?: { utcOffsetMinutes?: number }): Promise<FloorStatsView>;
  /** `GET /api/floor/runs/{id}`. */
  getRun(runId: string): Promise<RunView>;
  /** `GET /api/floor/archive` (#266): the Archive page; `cursor` pages back. */
  listArchivedRuns(q?: { cursor?: string }): Promise<ArchivedRunsView>;
  /** `GET /api/approvals`: every pending decision, plus the owner's own of the last 24 h (#220). */
  listApprovals(): Promise<ApprovalView[]>;
  /** `GET /api/approvals/{id}`: one approval, pending or decided by the owner at any time (#220). */
  getApproval(approvalId: string): Promise<ApprovalView>;
  /** `GET /api/connections`. */
  getConnections(): Promise<ConnectionsView>;
  /** `GET /api/agent`. */
  getAgent(): Promise<AgentView>;
  /** `GET /api/conversation`: the owner's conversation, newest page; `before` pages back. */
  getConversation(q?: { before?: string }): Promise<ConversationView>;
  /** `GET /api/conversation/earlier` (#303): newest first, at most 50, and how many there are. */
  listEarlierConversations(): Promise<EarlierConversationsView>;
  /** `GET /api/conversation/earlier/{id}`: one earlier conversation's turns; `before` pages back. */
  getEarlierConversation(conversationId: string, q?: { before?: string }): Promise<ConversationView>;
  /**
   * `GET /api/floor/runs/{id}/stream` (#220): `run_event` frames (`RunEventView`, SSE id
   * `<event_id>` or `f:<line>`), then one `run_end` (`RunEndView`; `state` null for a run that
   * no longer exists). Null where the browser has no EventSource.
   */
  openRunStream(runId: string): EventSource | null;
}

const UNREACHABLE = "Couldn't reach PartyFact. Try again.";

function query(params: Record<string, string | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) q.set(k, v);
  const s = q.toString();
  return s ? `?${s}` : "";
}

export function createViewsApi(http: Http): ViewsApi {
  async function view<T>(path: string): Promise<T> {
    let resp: Response;
    try {
      resp = await http.get(path);
    } catch {
      throw new ApiError(0, UNREACHABLE, "network");
    }
    const body: unknown = await resp.json().catch(() => null);
    if (!resp.ok) {
      const b = record(body);
      const detail = typeof b?.detail === "string" ? b.detail : null;
      throw new ApiError(resp.status, detail ?? (resp.status >= 500 ? UNREACHABLE : "That didn't work."));
    }
    if (body === null || typeof body !== "object") throw new ApiError(resp.status, UNREACHABLE, "bad_body");
    return body as T;
  }

  return {
    listRuns: (q = {}) =>
      view(`/api/floor${query({ repo: q.repo, shipped_cursor: q.shippedCursor })}`),
    getFloorStats: (q = {}) =>
      // 0 is the route's default, so it is left out with an unset one
      view(`/api/floor/stats${query({ utc_offset_minutes: q.utcOffsetMinutes ? String(q.utcOffsetMinutes) : undefined })}`),
    getRun: (runId) => view(`/api/floor/runs/${enc(runId)}`),
    listArchivedRuns: (q = {}) => view(`/api/floor/archive${query({ cursor: q.cursor })}`),
    listApprovals: () => view("/api/approvals"),
    getApproval: (approvalId) => view(`/api/approvals/${enc(approvalId)}`),
    getConnections: () => view("/api/connections"),
    getAgent: () => view("/api/agent"),
    getConversation: (q = {}) => view(`/api/conversation${query({ before: q.before })}`),
    listEarlierConversations: () => view("/api/conversation/earlier"),
    getEarlierConversation: (conversationId, q = {}) =>
      view(`/api/conversation/earlier/${enc(conversationId)}${query({ before: q.before })}`),
    openRunStream: (runId) => http.stream(`/api/floor/runs/${enc(runId)}/stream`),
  };
}
