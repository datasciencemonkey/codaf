/**
 * The wire shapes the frontend reads (#201): **the one seam between the UI and the contract.**
 *
 * - The Floorplan views (`RunView`, `ApprovalView`, `ConnectionsView`, `AgentView`,
 *   `ConversationView`, …) are generated: `schema.ts` comes from `shared/openapi.json` (#198)
 *   by `npm run api:gen`, and `views.ts` names them. They are re-exported here.
 * - The legacy routes the workstation reads, and every write, are hand-written below to match
 *   what those routes return; their request bodies are in the generated schema too.
 *
 * Rule: new code (`state/`, `floor/`, `api/fake/`) imports wire shapes from here only. The
 * shapes the old screens already declared are re-exported from their components unchanged.
 */

export type {
  AgentView,
  ApprovalView,
  ConnectionsView,
  ConversationView,
  DeviceFlowView,
  EvidencePackView,
  PreferenceView,
  RepoSummary,
  RunStage,
  RunState,
  RunsView,
  RunView,
  SkillAdditionView,
  SkillView,
  TurnView,
  WorkerView,
} from "./views";
export { ApiError } from "./views";

export type { A2UIEnvelope } from "../a2ui/A2UISurface";
export type {
  AttentionItem,
  BlockedCall,
  KnownAttentionKind,
  ProposalTicket,
} from "../components/AttentionQueue";
export type { NewPreferenceInput, PreferenceItem } from "../components/PreferencesPanel";
export type {
  GitHubDeviceFlowState,
  OmnigentStatusData,
  SetupStatusData,
} from "../components/SetupPanel";
export type { TerminalTab, UgTerminalStatus } from "../terminal/TerminalView";

import type { A2UIEnvelope } from "../a2ui/A2UISurface";
import type { AttentionItem } from "../components/AttentionQueue";
import type { TerminalTab } from "../terminal/TerminalView";

/** `GET /api/me`: who the session is and the CSRF token every write carries. */
export interface Me {
  csrfToken: string;
  devMode: boolean;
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

/** `GET /api/terminal/sessions`. */
export interface TerminalSessions {
  sessions: TerminalTab[];
  maxSessions: number | null;
}

/**
 * One line of a run's activity: the `run_event` frame's `data` in `shared/events.schema.json`
 * (#198, `RunEventView`). The live frames are not part of `openapi.json`, so they are written
 * out here. Until the backend emits these frames, `GET /api/runs/{id}/stream` sends today's
 * `codaf.events` rows, which `floor/runEvents.ts` reads into this shape (#209).
 */
export interface RunEventView {
  seq: number;
  at: string;
  /** `tool_call`, `tool_output`, … */
  kind: string;
  /** Untrusted: rendered as a text node only. */
  text: string;
  guardrail: "hook_denied" | "judge_blocked" | "judge_flagged" | null;
}
