/**
 * The wire shapes the frontend reads (#201): **the one seam between the UI and the contract.**
 *
 * - The Floorplan views (`RunView`, `ApprovalView`, `ConnectionsView`, `AgentView`,
 *   `ConversationView`, …) are generated: `schema.ts` comes from `shared/openapi.json` (#198)
 *   by `npm run api:gen`, and `views.ts` names them. They are re-exported here.
 * - The legacy routes the old workstation read, and every write, are hand-written below to match
 *   what those routes return; their request bodies are in the generated schema too.
 *
 * Rule: `state/`, `floor/` and `api/fake/` import wire shapes from here only.
 */

export type {
  AgentView,
  ApprovalView,
  ArchivedRunsView,
  ChatClosedView,
  ChatView,
  CloseRunReply,
  ConnectionsView,
  ConversationView,
  DeviceFlowView,
  EarlierConversationsView,
  EarlierConversationView,
  EvidencePackView,
  PreferenceView,
  PrUpdatedView,
  PullRequestLink,
  RepoSummary,
  RunArchiveReply,
  RunDeleteReply,
  RunEndView,
  RunEventView,
  RunStage,
  FloorStatsView,
  RepoFloorStats,
  RunState,
  RunsView,
  RunView,
  SkillAdditionView,
  SkillView,
  TurnView,
  UpdateMatter,
  UpdateSummary,
  WorkerMessageView,
  WorkerReplyView,
  WorkerView,
} from "./views";
export { ApiError } from "./views";

export type { A2UIEnvelope } from "../a2ui/A2UISurface";

import type { A2UIEnvelope } from "../a2ui/A2UISurface";

/* The legacy routes' shapes, as the old screens declared them (moved here when S9 retired those
   screens, #249). */

/** One output the injection judge scored (`runs/evidence.ts` says what the two kinds are). */
export interface JudgeFlag {
  tool: string | null;
  probability: number | null;
  /** true: the judge blocked the output. false: it flagged it and let it through. */
  blocked: boolean;
}

export type KnownAttentionKind =
  | "needs_human"
  | "awaiting_input"
  | "in_review"
  | "paused_auth"
  | "failed"
  | "ticket_approval"
  | "mcp_write_approval"
  | "auth_warning"
  | "stale_heartbeat"
  | "getting_started"
  | "injection"
  | "proposed_run";

/** One ticket of a `dispatch_run` proposal (#184); `title` is agent-drafted, untrusted text */
export interface ProposalTicket {
  issue_number: number;
  title: string;
  body_hash: string;
  paths: string[];
  depends_on: number[];
  est_usd: number;
  approved: boolean;
  /** Built server-side from the owner-registered factory repo, never from ticket text */
  issue_url?: string | null;
}

/** One call PartyFact's guard blocked (#191). `command` and `reason` are agent-written text. */
export interface BlockedCall {
  request_id: number;
  tool: string;
  command: string;
  /** The server's sha256 of `command`; the browser recomputes it before approving */
  command_sha256: string;
  reason?: string | null;
  approvable: boolean;
  /** Fixed server text, e.g. "Never approvable: PartyFact self-protection (...)" */
  not_approvable_reason?: string | null;
  status: "pending" | "approved" | "rejected" | (string & {});
  decision_note?: string | null;
}

export interface AttentionItem {
  /** Open union: a newer backend may send a kind this build does not know (generic card). */
  kind: KnownAttentionKind | (string & {});
  id: string;
  run_id?: string;
  factory_id?: string;
  issue_number?: number;
  title?: string;
  est_usd?: number;
  question?: string;
  summary?: string;
  body_hash?: string;
  paths?: string[];
  depends_on?: number[];
  approval_id?: string;
  tool_name?: string;
  args_json?: Record<string, unknown>;
  args_sha256?: string;
  /** The MCP service the write runs on (#184); null for a write queued before it (reject only) */
  mcp_service?: string | null;
  auth_state?: string;
  pr_url?: string | null;
  /** Built server-side from the owner-registered factory repo, never from ticket text */
  issue_url?: string | null;
  attempt?: number;
  worker_id?: string;
  fencing_epoch?: number;
  age_seconds?: number;
  last_seen?: string | null;
  github_signed_in?: boolean;
  /** injection (#157, #175): one card per run from the worker-recorded run_results */
  blocked_total?: number;
  flagged_total?: number;
  /** At most 3, blocks first; each `tool` is agent-written (validated server-side) */
  top?: JudgeFlag[];
  /** Results recorded in the last 24 h (database clock): only then does the card count in (N) */
  recent?: boolean;
  /** proposed_run (#184): a main-agent `dispatch_run` request waiting for the owner */
  intake_id?: number;
  tickets?: ProposalTicket[];
  /** Proposed issues with no ticket any more: the proposal can only be dismissed */
  unknown_issues?: number[];
  created_at?: string;
  /** awaiting_input (#191): blocked calls waiting for Approve or Reject */
  approvals?: BlockedCall[];
  /** The next attempt needs the secure-code sign-in (spec §6.4) */
  sign_in_required?: boolean;
}

export interface PreferenceItem {
  pref_id: string;
  scope: "factory" | "global";
  factory_id: string | null;
  pref_key: string;
  value_text: string;
  raw_signal: string;
  status: "quarantined" | "active" | "superseded";
  source_type: string;
}

export interface NewPreferenceInput {
  factory_id: string;
  pref_key: string;
  value_text: string;
  raw_signal: string;
}

export interface SetupStatusData {
  min_databricks_cli: string;
  databricks_auth_state: string;
  github_authenticated: boolean;
  github_login: string | null;
  tools: Record<
    string,
    { binary: string; required: boolean; min_version: string; installed: boolean; path: string | null }
  >;
}

export interface OmnigentStatusData {
  enabled: boolean;
  running: boolean;
  paused_for_auth: boolean;
  server_url: string | null;
}

export interface GitHubDeviceFlowState {
  flow_id: string;
  user_code: string;
  verification_uri: string;
  interval: number;
  polling: boolean;
  error?: string | null;
}

/** `GET /api/me`: who the session is and the CSRF token every write carries. */
export interface Me {
  csrfToken: string;
  devMode: boolean;
  /** The edition (#373): false is the validation app, which has no developer route. */
  developerMode: boolean;
  ownerUser: string | null;
  appHost: string | null;
}

/** `GET /api/auth/status`. */
export interface AuthStatus {
  authState: string | null;
}

/** `GET /api/github/auth/status`. */
export interface GitHubStatus {
  /** The login, "authenticated" when the backend gave none, or null when signed out. */
  login: string | null;
  configured: boolean | null;
}

/** `POST /api/github/auth/start`. */
export interface GitHubDeviceStart {
  flow_id: string;
  user_code: string;
  verification_uri: string;
  interval?: number;
  /** Seconds until the code expires (the backend passes GitHub's value through). */
  expires_in?: number;
}

/** `POST /api/github/auth/poll`. */
export interface GitHubPoll {
  status?: "authenticated" | "pending" | (string & {});
  error?: string;
  login?: string;
}

/** One registered factory: today's per-repo record (the Floor drops the concept, spec §6.4). */
export interface FactorySummary {
  factory_id: string;
  name: string;
  config_version: number;
  config: {
    intent: string;
    repo: string;
    execution_target: string;
    /** The agent the worker runs: the live event colours the factory's runs by it (#169). */
    harness?: string;
    engine?: string;
    allowed_paths?: string[];
  };
}

/** The register-a-factory form's fields. */
export interface NewFactoryInput {
  factory_id: string;
  name: string;
  repo: string;
  intent: string;
  execution_target: "sandbox" | "in_app";
}

/** One run as `GET /api/runs` lists it. */
export interface RunSummary {
  run_id: string;
  factory_id: string;
  issue_number: number;
  attempt: number;
  target: string;
  state: string;
  pr_url?: string | null;
  report_json?: Record<string, unknown> | null;
  ssh_command?: string | null;
  summary?: string | null;
  title?: string | null;
  last_event_at?: string | null;
  /** #145: the run's results (validated by `parseRunResults`). */
  results?: unknown;
  sign_in_required?: boolean;
}

/** `GET /api/worker/status`; `online` is null until a heartbeat exists. */
export interface WorkerStatus {
  paused: boolean | null;
  online: boolean | null;
  heartbeatAgeSeconds: number | null;
}

/** `GET /api/attention`. */
export interface AttentionList {
  items: AttentionItem[];
  /** The worker's pause flag, when the backend includes it. */
  workerPaused: boolean | null;
}

/** `POST /api/tickets/{factory}/{issue}/approve`. */
export interface TicketLaunch {
  run_id?: string | null;
  run_state?: string | null;
  already_active?: boolean;
}

/** `POST /api/proposals/{id}/approve`. */
export interface ProposalLaunch {
  tickets?: { run_id?: string | null }[];
}

/** `POST /api/github/factories/{id}/sync`. */
export interface SyncResult {
  repo?: string;
  synced?: number;
  needs_approval?: number;
}

/** `POST /api/runs/{id}/retry`. */
export interface RetryResult {
  run_id: string;
  attempt: number;
}

/** One saved chat thread in `GET /api/a2ui/conversations`. */
export interface ConversationSummary {
  conversation_id: string;
  factory_id: string | null;
  mode: string;
  title: string;
  updated_at: string | null;
}

/** `GET /api/a2ui/conversations/{id}`. */
export interface ConversationDetail {
  conversation_id: string;
  mode?: string;
  turns?: Array<{ surface_id: string; mode?: string; prompt?: string; envelope: A2UIEnvelope }>;
}

export type PromptMode = "ask_genie" | "plan_coding";

/** `POST /api/a2ui/turn`: a 202 names the live stream; a 200 is the finished card. */
export type TurnReply =
  | A2UIEnvelope
  | { status: string; conversation_id?: string; surface_id: string; stream_url: string };

/** How far the Browser Terminal's coding agents are (#126). */
export type UgPhase =
  | "idle"
  | "provisioning"
  | "awaiting_bearer"
  | "awaiting_session"
  | "ready"
  | "error"
  | "disabled";

export interface TerminalTab {
  session_id: string;
  ssh_command?: string | null;
}

export interface UgComponentStatus {
  ready: boolean;
  version?: string | null;
}

/** Terminal auth (#121): who `databricks` runs as in the PTY. Never carries token material. */
export interface TerminalAuthStatus {
  mode: string;
  cli_auth?: string;
  scopes?: string[];
  ready?: boolean;
  /** Where the served bearer came from ("obo", "broker", ...). */
  origin?: string | null;
  /** e.g. "default_profile": a ~/.databrickscfg default profile outranks this wiring. */
  conflict?: string | null;
}

export interface UgTerminalStatus {
  phase?: UgPhase;
  /** #128: false when the app runs with enable_terminal=false (then phase is "disabled"). */
  enabled?: boolean;
  step?: string | null;
  error?: string | null;
  auto_provision?: boolean;
  components?: Partial<
    Record<"ug" | "databricks_cli" | "claude" | "codex" | "configured" | "bearer", UgComponentStatus>
  >;
  installed: boolean;
  ug_path?: string | null;
  ug_version?: string | null;
  configured: boolean;
  workspace_host?: string;
  model_location?: string;
  default_claude_model?: string;
  default_codex_model?: string;
  bearer_ready?: boolean;
  installing?: boolean;
  last_error?: string | null;
  auth?: TerminalAuthStatus | null;
}

/** `GET /api/terminal/sessions`. */
export interface TerminalSessions {
  sessions: TerminalTab[];
  maxSessions: number | null;
}
