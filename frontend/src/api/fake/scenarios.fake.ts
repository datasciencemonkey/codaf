import { everyStage, everyWait, seedValidations, type ValidationsWorld } from "./validations.fake";
import type {
  ApprovalView,
  AttentionItem,
  ConversationDetail,
  ConversationSummary,
  FactorySummary,
  OmnigentStatusData,
  PreferenceItem,
  RunSummary,
  RunView,
  SetupStatusData,
} from "../types";
import { agentFixture, type AgentFixture } from "./agent.fake";
import { emptyConversation, type FakeConversation } from "./conversation.fake";
import type { FakeSandboxes } from "./sandboxes.fake";
import type { FakeEarlier } from "./earlier.fake";
import { seedChat, withHistory, type FakeChat } from "./chat.fake";
import { VIA_APP, viaMcp, type CameIn } from "./via.fake";
import type { FakeTerminal } from "./terminal.fake";

/**
 * The Floorplan scenarios (spec §7.3; the GitHub-held two since #260, `archive` for #266, `everySection` for #293), as today's route payloads. Every payload is typed
 * with `satisfies` against `../types`, so a shape change there breaks the build here first.
 */
export const SCENARIOS = [
  "firstRun",
  "connecting",
  "runsInFlight",
  "needsApproval",
  "prShipped",
  "errors",
  "multiRepo",
  "githubHeld",
  "githubNotSetUp",
  "archive",
  "reuseSandbox",
  "everySection",
  "statusWeek",
  "chatOpen",
  "openTerminal",
  "validations",
  "validationWaits",
] as const;

export type ScenarioName = (typeof SCENARIOS)[number];

export function isScenario(name: string | null | undefined): name is ScenarioName {
  return (SCENARIOS as readonly string[]).includes(name ?? "");
}

/** A run's next move: at `at` ms after the scenario starts, the fake applies it. */
export interface RunStep {
  at: number;
  state?: string;
  pr_url?: string;
  results?: unknown;
  /** One `run_event` the run's stream emits (and the transcript keeps). */
  event?: { type: string; text?: string; command?: string };
  /** The run stops to ask the owner to allow a blocked command (`firstSession.fake.ts`). */
  ask?: true;
  /** Its Omni session from now on (an attempt's session going live, #349). */
  omni_session?: RunView["omni_session"];
}

export interface FakeRun extends RunSummary {
  /** `run_event` payloads so far, oldest first. */
  events: string[];
  script: RunStep[];
  /** What GitHub last said about the run's PR (`PullRequestView.state`); unset: not asked yet. */
  pr_state?: "open" | "merged" | "closed";
  /** The bay number, when it is not the issue's: a later attempt of a ticket is a new bay. */
  seq?: number;
  /** Its Omnigent session, when the attempt ran in one (`RunView.omni_session`). */
  omni_session?: RunView["omni_session"];
  /** When the owner archived it with its attempt chain (#266); unset or null: on the Floor. */
  archived_at?: string | null;
  /** A Gate hold the worker recorded for this queued run (`RunView.held_reason`, #302); unset: none. */
  held_reason?: RunView["held_reason"];
  /** The attempt this one retried or resumed (`RunView.parent_run_id`, #278); unset: none. */
  parent_run_id?: string | null;
  /** The owner's reusable Sandbox it ran in (#290, `sandboxes.fake.ts`); unset: a new one. */
  box?: string;
  /** How Open terminal's relay treats it (#349, `terminal.fake.ts`); unset: it attaches. */
  terminal?: FakeTerminal;
}

export interface World {
  /** The fake's clock, epoch ms. */
  now: number;
  /** When the scenario started (scripts count from here). */
  start: number;
  csrf: string;
  /** The validation view's record (#379). */
  validations: ValidationsWorld;
  /** `developer_mode` false is the validation app (#373). */
  me: { dev_mode: boolean; developer_mode: boolean; owner_user: string; app_host: string };
  /** `CODAF_ENABLE_RUN_TERMINAL` (#348, #349): Open terminal on runs; unset: off, as the default build. */
  runTerminal?: boolean;
  authState: string;
  /** `flowId` + `expiresAt` (epoch ms): a GitHub device flow in progress; polls left until approved. */
  github: { configured: boolean; login: string | null; pollsUntilAuth: number; flowId: string | null; expiresAt?: number | null };
  secureCode: {
    state: "signed_out" | "signed_in" | "sign_in_again" | "unavailable";
    renewsUntil: number | null;
    flowId: string | null;
    expiresAt?: number | null;
    triesLeft?: number;
  };
  worker: { paused: boolean; online: boolean | null; heartbeat_age_seconds: number | null };
  factories: FactorySummary[];
  runs: FakeRun[];
  attention: AttentionItem[];
  conversations: ConversationSummary[];
  details: Record<string, ConversationDetail>;
  /** The owner's one conversation, as `GET /api/conversation` pages it (`conversation.fake.ts`). */
  conversation: FakeConversation;
  preferences: PreferenceItem[];
  /** The Agent sheet: skills, where they are stored, reviews (`agent.fake.ts`). */
  agent: AgentFixture;
  /** The Sandbox setting and reusable Sandboxes (#290, `sandboxes.fake.ts`); unset: none yet. */
  sandboxes?: FakeSandboxes;
  setup: SetupStatusData;
  omnigent: OmnigentStatusData;
  /** Route keys ("GET /api/runs", "POST /api/a2ui/turn", …) that answer with a fixed error. */
  failures: Record<string, { status: number; body: unknown }>;
  /** Streams that drop as soon as they open (the `errors` scenario). */
  dropStreams: boolean;
  /** Runs whose question the owner answered: they wait for the worker's next step, as live. */
  answered: string[];
  /**
   * The owner's decisions, as `GET /api/approvals` lists them for 24 h and
   * `GET /api/approvals/{id}` finds them at any time (#220): decided views, newest last.
   */
  decisions: ApprovalView[];
  /** Each flagged run's newest `run_results` event id: a dismissal must echo it (#220). */
  flagEvents: Record<string, number>;
  /** The conversations New conversation replaced, newest first (#303, `earlier.fake.ts`). */
  earlier?: FakeEarlier[];
  /** Worker chats and update summaries by run id (#312, `chat.fake.ts`); unset: `chat: null`. */
  chats?: Record<string, FakeChat>;
  /** Where each pending run proposal came in, by intake id (#346, `via.fake.ts`); unset: the app. */
  proposalVia?: Record<number, CameIn>;
  seq: number;
  /** Runs queued here follow the first session's script (the `firstRun` scenario, S6). */
  firstSession?: boolean;
  /** Chains the owner deleted (#266), as the audit rows answer a repeated delete. */
  deletions?: { run_ids: string[]; deleted_at: string }[];
}

const SEC = 1000;
const MIN = 60 * SEC;
const HOUR = 60 * MIN;

function factory(id: string, repo: string, harness: "claude" | "codex"): FactorySummary {
  return {
    factory_id: id,
    name: repo.split("/")[1],
    config_version: 1,
    config: { intent: `Validate ${repo} for the partner programme`, repo, execution_target: "sandbox", harness },
  } satisfies FactorySummary;
}

const CONNECTOR = factory("acme-connector", "acme/connector", "claude");
const MCP = factory("acme-mcp", "acme/mcp-server", "codex");
const SHARE = factory("acme-share", "acme/share", "claude");
// Live (#267): a dev factory kept the URL it was asked for as its repo
const BY_URL = factory("live-test", "https://github.com/datasciencemonkey/partyfact-live-test", "claude");

function evidence(overall: "PASS" | "WARN" | "FAIL", pass: number, warn: number, fail: number) {
  return {
    status: "built",
    title: "Partner validation evidence",
    programme: "connected_isv",
    pwaf: { overall, summary: { PASS: pass, WARN: warn, FAIL: fail, SKIP: 1 } },
    user_agent: { found: overall !== "FAIL", hits_total: overall === "FAIL" ? 0 : 3 },
    url_scan: { found: false, hits_total: 0 },
    build_report: "found",
    files: [],
    zip_url: null,
  };
}

export function shippedResults(summary: string, overall: "PASS" | "WARN" | "FAIL" = "PASS") {
  return {
    outcome: "pr_opened",
    recorded: true,
    result_status: "success",
    summary,
    hook_denials: [],
    hook_denials_total: 0,
    judge_flags: [],
    judge_flags_total: 0,
    judge_blocked_total: 0,
    evidence: evidence(overall, overall === "FAIL" ? 9 : 18, overall === "WARN" ? 2 : 0, overall === "FAIL" ? 3 : 0),
  };
}

const ev = (at: number, type: string, text: string, extra: Record<string, unknown> = {}) =>
  JSON.stringify({ type, at: new Date(at).toISOString(), text, ...extra });

interface RunSeed {
  n: number;
  factory: FactorySummary;
  state: string;
  title: string;
  ago: number;
  attempt?: number;
  pr?: number;
  pr_state?: FakeRun["pr_state"];
  results?: unknown;
  summary?: string;
  script?: RunStep[];
}

function seedRun(now: number, s: RunSeed): FakeRun {
  const id = `run_${String(s.n).padStart(2, "0")}${s.factory.factory_id.slice(5, 9)}`;
  const at = now - s.ago;
  return {
    run_id: id,
    factory_id: s.factory.factory_id,
    issue_number: s.n,
    attempt: s.attempt ?? 1,
    target: "sandbox",
    state: s.state,
    title: s.title,
    summary: s.summary ?? null,
    last_event_at: new Date(at).toISOString(),
    pr_url: s.pr ? `https://github.com/${s.factory.config.repo}/pull/${s.pr}` : null,
    results: s.results,
    // A queued run has no Sandbox yet, so nothing has run: its feed is empty, as live (#269)
    events:
      s.state === "queued"
        ? []
        : [
            ev(at - 2 * MIN, "run_started", `Sandbox pf-run-${s.n} started`),
            ev(at - MIN, "tool_call", "", { command: "git clone --depth 1 " + s.factory.config.repo }),
            ev(at, "tool_output", "Cloned; reading the repository"),
          ],
    script: s.script ?? [],
    ...(s.pr_state ? { pr_state: s.pr_state } : {}),
  } satisfies FakeRun;
}

const SETUP: SetupStatusData = {
  min_databricks_cli: "0.250.0",
  databricks_auth_state: "INTERACTIVE_OBO_ONLY",
  github_authenticated: false,
  github_login: null,
  tools: {
    git: { binary: "git", required: true, min_version: "2.40", installed: true, path: "/usr/bin/git" },
  },
};

const OMNIGENT: OmnigentStatusData = { enabled: false, running: false, paused_for_auth: false, server_url: null };

const PREFERENCES: PreferenceItem[] = [
  {
    pref_id: "pref_1",
    scope: "global",
    factory_id: null,
    pref_key: "tests",
    value_text: "Always run pytest -q before a PR",
    raw_signal: "always run the tests first",
    status: "active",
    source_type: "auto_distilled",
  },
  {
    pref_id: "pref_2",
    scope: "factory",
    factory_id: "acme-connector",
    pref_key: "merge",
    value_text: "Use squash merges on acme/connector",
    raw_signal: "squash it, we always squash on the connector",
    status: "quarantined",
    source_type: "llm_suggested",
  },
  {
    pref_id: "pref_3",
    scope: "global",
    factory_id: null,
    pref_key: "style",
    value_text: "Keep commit titles under 60 characters",
    raw_signal: "commit titles should be short",
    status: "active",
    source_type: "human_prefer",
  },
];

/** The codes the fake device flows show, and the confirmation code its Databricks accepts. */
export const FAKE_CODES = { github: "C461-CF3C", databricks: "QWRT-7XKD", confirmation: "AB12-CD34" } as const;
/** How long a fresh code lasts: GitHub's 15 minutes and the secure-code default of 10. */
export const FAKE_CODE_TTL = { github: 15 * MIN, databricks: 10 * MIN } as const;

/** The world every scenario starts from: SSO only, nothing connected, nothing run. */
function baseWorld(now: number): World {
  return {
    now,
    start: now,
    validations: seedValidations(),
    csrf: "fake-csrf",
    me: { dev_mode: false, developer_mode: true, owner_user: "you@partner.com", app_host: "partner.cloud.databricks.com" },
    authState: "INTERACTIVE_OBO_ONLY",
    github: { configured: true, login: null, pollsUntilAuth: 2, flowId: null },
    secureCode: { state: "signed_out", renewsUntil: null, flowId: null },
    worker: { paused: false, online: true, heartbeat_age_seconds: 4 },
    factories: [],
    runs: [],
    attention: [],
    conversations: [],
    details: {},
    conversation: emptyConversation(),
    preferences: [],
    agent: agentFixture("signed_out", now),
    setup: SETUP,
    omnigent: OMNIGENT,
    failures: {},
    dropStreams: false,
    answered: [],
    decisions: [],
    flagEvents: {},
    seq: 100,
  };
}

/** Both sign-ins done, as after a first session. */
function connected(w: World): World {
  return {
    ...w,
    authState: "RUNNING",
    github: { ...w.github, login: "partner-dev" },
    secureCode: { state: "signed_in", renewsUntil: Math.floor(w.now / 1000) + 20 * 3600, flowId: null },
    agent: agentFixture("connected", w.now),
    setup: { ...SETUP, databricks_auth_state: "RUNNING", github_authenticated: true, github_login: "partner-dev" },
    // Copies: the fake's writes change them in place
    preferences: PREFERENCES.map((pref) => ({ ...pref })),
  };
}

function withConversation(w: World): World {
  const id = "conv_fake_1";
  return {
    ...w,
    conversations: [
      { conversation_id: id, factory_id: CONNECTOR.factory_id, mode: "plan_coding", title: "validate acme/connector", updated_at: new Date(w.now - 5 * MIN).toISOString() },
    ],
    details: { [id]: { conversation_id: id, mode: "plan_coding", turns: [] } },
  };
}

const SHIPPED_TITLES = [
  "check the User-Agent",
  "OAuth instead of PATs",
  "validate the share",
  "pagination on list endpoints",
  "retry on 429",
  "Unity Catalog lineage",
  "token refresh",
  "error codes",
  "SQL warehouse warm-up",
  "Delta Sharing recipient",
  "MCP tool schema",
  "connector docs",
];

function shipped(now: number, from: number, count: number, factories: FactorySummary[]): FakeRun[] {
  return Array.from({ length: count }, (_, i) => {
    const f = factories[i % factories.length];
    const overall = i === 1 ? "WARN" : i === 4 ? "FAIL" : "PASS";
    return seedRun(now, {
      n: from - i,
      factory: f,
      state: i % 3 === 0 ? "done" : "in_review",
      title: SHIPPED_TITLES[i % SHIPPED_TITLES.length],
      ago: (i + 1) * 5 * HOUR,
      pr: 40 - i,
      // The worker has asked GitHub about the older ones: most merged, one closed unmerged
      pr_state: i === 0 ? undefined : i === 2 ? "closed" : i % 2 === 1 ? "merged" : "open",
      results: shippedResults(`Opened PR #${40 - i} with the evidence pack`, overall),
    });
  });
}

function runsInFlight(now: number): World {
  const w = withConversation(connected(baseWorld(now)));
  const runs = [
    seedRun(now, {
      n: 8,
      factory: CONNECTOR,
      state: "running",
      title: "check the User-Agent",
      ago: 4 * SEC,
      script: [
        { at: 3 * SEC, event: { type: "tool_call", text: "", command: "pytest -q" } },
        { at: 6 * SEC, event: { type: "tool_output", text: "12 passed in 3.1s" } },
        { at: 9 * SEC, event: { type: "tool_call", text: "", command: "git diff --stat" } },
        { at: 14 * SEC, state: "publishing", event: { type: "publishing", text: "Checking the bundle before the pull request" } },
        { at: 22 * SEC, state: "in_review", pr_url: "https://github.com/acme/connector/pull/42", results: shippedResults("Opened PR #42 with the evidence pack"), event: { type: "pr_opened", text: "Opened PR #42" } },
      ],
    }),
    seedRun(now, {
      n: 7,
      factory: CONNECTOR,
      state: "publishing",
      title: "OAuth token refresh",
      ago: 20 * SEC,
      script: [
        { at: 8 * SEC, state: "in_review", pr_url: "https://github.com/acme/connector/pull/41", results: shippedResults("Opened PR #41 with the evidence pack"), event: { type: "pr_opened", text: "Opened PR #41" } },
      ],
    }),
    seedRun(now, {
      n: 9,
      factory: CONNECTOR,
      state: "dispatched",
      title: "retry on 429",
      ago: 2 * SEC,
      script: [{ at: 5 * SEC, state: "running", event: { type: "run_started", text: "Agent started in Sandbox pf-run-9" } }],
    }),
    seedRun(now, {
      n: 10,
      factory: CONNECTOR,
      state: "queued",
      title: "pagination on list endpoints",
      ago: 1 * SEC,
      script: [
        { at: 10 * SEC, state: "dispatched", event: { type: "dispatched", text: "Sandbox pf-run-10 starting" } },
        { at: 16 * SEC, state: "running", event: { type: "run_started", text: "Agent started" } },
      ],
    }),
    ...shipped(now, 6, 2, [CONNECTOR]),
  ];
  return { ...w, factories: [CONNECTOR], runs };
}

function needsApproval(now: number): World {
  const w = withConversation(connected(baseWorld(now)));
  const blocked = seedRun(now, { n: 5, factory: CONNECTOR, state: "awaiting_input", title: "check the User-Agent", ago: 40 * SEC });
  const question = seedRun(now, { n: 6, factory: MCP, state: "awaiting_input", title: "OAuth instead of PATs", ago: MIN });
  const flagged = seedRun(now, {
    n: 4,
    factory: CONNECTOR,
    state: "in_review",
    title: "connector docs",
    ago: 2 * HOUR,
    pr: 39,
    results: {
      ...shippedResults("Opened PR #39 with the evidence pack", "WARN"),
      judge_flags: [{ tool: "WebFetch", probability: 0.97, blocked: true }],
      judge_flags_total: 1,
      judge_blocked_total: 1,
    },
  });
  const stopped = seedRun(now, {
    n: 3,
    factory: MCP,
    state: "failed",
    title: "MCP tool schema",
    ago: 3 * HOUR,
    summary: "pytest failed: 2 tests in test_oauth.py",
  });
  const attention: AttentionItem[] = [
    {
      kind: "proposed_run",
      id: "proposal:3",
      intake_id: 3,
      factory_id: SHARE.factory_id,
      summary: "The agent wants to start one run",
      tickets: [
        { issue_number: 11, title: "validate the share", body_hash: "sha256:11", paths: ["share/"], depends_on: [], est_usd: 0.9, approved: false, issue_url: "https://github.com/acme/share/issues/11" },
      ],
      created_at: new Date(now - 30 * SEC).toISOString(),
    },
    {
      kind: "awaiting_input",
      id: blocked.run_id,
      run_id: blocked.run_id,
      factory_id: CONNECTOR.factory_id,
      question: "I need to force-push to fix the branch history.",
      approvals: [
        {
          request_id: 1,
          tool: "Bash",
          command: "git push --force origin main",
          command_sha256: "d20c97f7d0825f2f93cb4052cd7e62799a2f731d5cecc35b5e6e21910362d940",
          reason: "the branch has a bad merge commit",
          approvable: true,
          status: "pending",
        },
        {
          request_id: 2,
          tool: "Bash",
          command: "rm -rf ~/.claude/settings.json",
          command_sha256: "259a8caa83b5e23cab79873007a58f5e4d93c3621cd95299994bb0791b1cf34f",
          reason: "reset the agent settings",
          approvable: false,
          not_approvable_reason: "Never approvable: PartyFact self-protection (hooks and settings)",
          status: "pending",
        },
      ],
    },
    {
      kind: "awaiting_input",
      id: question.run_id,
      run_id: question.run_id,
      factory_id: MCP.factory_id,
      question: "Which OAuth scope should the test use?",
    },
    {
      kind: "mcp_write_approval",
      id: "mcp:9",
      approval_id: "mcp_9",
      tool_name: "genie_create_space",
      args_json: { title: "Connector usage", tables: ["main.acme.events"] },
      args_sha256: "sha256:mcp9",
      mcp_service: "genie-one",
    },
    {
      kind: "injection",
      id: `injection:${flagged.run_id}`,
      run_id: flagged.run_id,
      factory_id: CONNECTOR.factory_id,
      blocked_total: 1,
      flagged_total: 0,
      top: [{ tool: "WebFetch", probability: 0.97, blocked: true }],
      recent: true,
    },
    {
      kind: "failed",
      id: `failed:${stopped.run_id}`,
      run_id: stopped.run_id,
      factory_id: MCP.factory_id,
      attempt: 1,
      summary: stopped.summary ?? undefined,
    },
  ];
  return {
    ...w,
    factories: [CONNECTOR, MCP, SHARE],
    runs: [blocked, question, flagged, stopped],
    attention,
    agent: agentFixture("review", now),
    // An Agent Bricks agent proposed the run through PartyFact's /mcp (#346)
    proposalVia: { 3: viaMcp("Agent Bricks") },
    flagEvents: { [flagged.run_id]: 4204 },
    // Approved in another tab four minutes ago: after a reload it is still a receipt
    decisions: [decidedProposal(now, 2, 4 * MIN, SHARE, { issue_number: 10, title: "recipient token refresh" })],
  };
}

/** A run proposal the owner approved `ago` ms before `now`, as the decided list shows it. */
export function decidedProposal(
  now: number,
  intakeId: number,
  ago: number,
  f: FactorySummary,
  run: { issue_number: number; title: string }
): ApprovalView {
  const at = new Date(now - ago).toISOString();
  return {
    approval_id: `proposal:${intakeId}`,
    kind: "run_proposal",
    status: "approved",
    created_at: new Date(now - ago - MIN).toISOString(),
    decided_at: at,
    run_id: null,
    seq: null,
    repo: f.config.repo,
    actions: [],
    requires_hold: false,
    agent_text: "The agent wants to start one run",
    proposal: {
      runs: [
        {
          repo: f.config.repo,
          intent: run.title,
          agent: f.config.harness === "codex" ? "codex" : "claude",
          title: run.title,
          issue_number: run.issue_number,
          body_hash: `sha256:${run.issue_number}`,
          paths: [],
          depends_on: [],
          est_usd: 0.9,
          issue_url: `https://github.com/${f.config.repo}/issues/${run.issue_number}`,
        },
      ],
      unknown_issues: [],
      ...VIA_APP,
    },
    command: null,
    tool_write: null,
    question: null,
    flag: null,
    receipt: "Approved",
  };
}

function prShipped(now: number): World {
  const w = withConversation(connected(baseWorld(now)));
  const shipping = seedRun(now, {
    n: 13,
    factory: CONNECTOR,
    state: "publishing",
    title: "SQL warehouse warm-up",
    ago: 6 * SEC,
    script: [
      { at: 4 * SEC, state: "in_review", pr_url: "https://github.com/acme/connector/pull/43", results: shippedResults("Opened PR #43 with the evidence pack"), event: { type: "pr_opened", text: "Opened PR #43" } },
    ],
  });
  return { ...w, factories: [CONNECTOR, MCP], runs: [shipping, ...shipped(now, 12, 12, [CONNECTOR, MCP])] };
}

function multiRepo(now: number): World {
  const w = needsApproval(now);
  const extra = [
    seedRun(now, { n: 14, factory: SHARE, state: "running", title: "validate the share", ago: 8 * SEC }),
    seedRun(now, { n: 15, factory: MCP, state: "queued", title: "retry on 429", ago: 3 * SEC }),
    seedRun(now, { n: 16, factory: CONNECTOR, state: "running", title: "token refresh", ago: 12 * SEC }),
    ...shipped(now, 2, 2, [SHARE, MCP]),
  ];
  return { ...w, runs: [...extra, ...w.runs] };
}

/**
 * After an app restart (#250, #258): the GitHub token lived in memory, so GitHub is disconnected
 * and the worker holds every queued run. A run tried again left its stopped first attempt behind
 * (`needs_human`, history now); one run dispatched before the restart is still working.
 */
function githubHeld(now: number): World {
  const w = withConversation(connected(baseWorld(now)));
  const first: FakeRun = {
    ...seedRun(now, {
      n: 21,
      factory: CONNECTOR,
      state: "needs_human",
      title: "check the User-Agent",
      ago: 20 * MIN,
      summary: "Stopped: the agent needs a person to look at the failing auth test",
    }),
    // The session outlives its Sandbox: the ended attempt keeps its link
    omni_session: { state: "ended", url: `https://${w.me.app_host}/omnigent/c/sess_21?o=7474`, ended_at: new Date(now - 20 * MIN).toISOString() },
  };
  // The retry route's event, which the server shows as its raw data (#260)
  const retried = ev(now - 40 * SEC, "run_retried", JSON.stringify({ attempt: 2, parent_run_id: first.run_id }));
  const again: FakeRun = {
    ...seedRun(now, { n: 21, factory: CONNECTOR, state: "queued", title: "check the User-Agent", ago: 40 * SEC, attempt: 2 }),
    run_id: "run_21b",
    seq: 24,
    events: [retried],
    parent_run_id: first.run_id,
  };
  // Dispatched before the restart and still working, in an Omni session that is live now
  const live: FakeRun = {
    ...seedRun(now, { n: 26, factory: BY_URL, state: "running", title: "check that every request sends the partner User-Agent, including retries and the token refresh", ago: 3 * SEC }),
    omni_session: { state: "live", url: `https://${w.me.app_host}/omnigent/c/sess_26?o=7474`, ended_at: null },
  };
  live.events.push(
    ev(now - 2 * SEC, "assistant", "I read the connector's HTTP client. Every request goes through one session, so I'll check the User-Agent there, then the retry and token-refresh paths, which build their own requests.")
  );
  const codex = seedRun(now, { n: 23, factory: MCP, state: "running", title: "OAuth instead of PATs", ago: 5 * SEC });
  codex.events.push(ev(now - SEC, "item.completed", JSON.stringify({ item: { id: "item_4", type: "agent_message", text: "The PAT path is gone; the OAuth flow passes the schema check." } })));
  const runs = [
    live,
    seedRun(now, { n: 25, factory: MCP, state: "queued", title: "retry on 429", ago: 10 * SEC }),
    again,
    codex,
    first,
    ...shipped(now, 2, 2, [MCP]),
  ];
  return { ...w, github: { ...w.github, login: null }, factories: [CONNECTOR, MCP, BY_URL], runs };
}

/**
 * Every section at once (#293): `multiRepo`'s Needs you, Working and Shipped, plus a run that is
 * publishing, one that has gone quiet (no event for three minutes), an attempt chain (a failed
 * first try whose retry is working: one bay), a queued run the Gate holds, and a cancelled run
 * under Stopped.
 */
function everySection(now: number): World {
  const w = multiRepo(now);
  // The Gate holds run 15: acme/mcp-server's other run may change the same files (#302)
  for (const run of w.runs) {
    if (run.state === "queued") {
      run.held_reason = { check: "file_overlap", caption: "Waiting for another run on this repo to finish: both may change the same files." };
    }
  }
  const publishing = seedRun(now, { n: 18, factory: SHARE, state: "publishing", title: "recipient token docs", ago: 5 * SEC });
  const quiet = seedRun(now, { n: 17, factory: MCP, state: "running", title: "schema check on every tool", ago: 3 * MIN });
  const chain = [2, 1].map((attempt) => ({
    ...seedRun(now, {
      n: 19,
      factory: CONNECTOR,
      state: attempt === 1 ? "failed" : "running",
      title: "error codes",
      ago: attempt === 1 ? 25 * MIN : 6 * SEC,
      attempt,
      summary: attempt === 1 ? "pytest failed: 1 test in test_errors.py" : undefined,
    }),
    run_id: `run_19conn${attempt}`,
    // As live, each attempt is its own bay number, and the retry names the attempt it retried
    seq: 18 + attempt,
    parent_run_id: attempt === 2 ? "run_19conn1" : null,
  }));
  const cancelled = seedRun(now, { n: 12, factory: SHARE, state: "cancelled", title: "share audit log", ago: 40 * MIN });
  return { ...w, runs: [...chain, publishing, quiet, cancelled, ...w.runs] };
}

/**
 * How many pull requests acme/connector, acme/mcp-server and acme/share shipped on each of the
 * last seven days, oldest day first; the last entry is today (#320).
 */
const WEEK_PLAN: readonly (readonly [number, number, number])[] = [
  [1, 1, 0],
  [2, 1, 1],
  [0, 1, 0],
  [2, 0, 1],
  [3, 1, 1],
  [1, 0, 1],
  [2, 1, 0],
];

/**
 * A week on the Floor (#320, the status chart): `everySection`'s Needs you, Working and
 * Stopped, and in place of its two shipped runs the pull requests three repos shipped over the
 * last seven days (the owner's own days: today's shipped before `now`). Bay numbers follow the
 * order they shipped in; the unfinished runs come after them.
 */
function statusWeek(now: number): World {
  const w = everySection(now);
  const midnight = new Date(now);
  midnight.setHours(0, 0, 0, 0);
  const repos = [CONNECTOR, MCP, SHARE];
  const shippedAt: { at: number; factory: FactorySummary }[] = [];
  WEEK_PLAN.forEach((counts, d) => {
    const day = new Date(midnight);
    day.setDate(day.getDate() - (WEEK_PLAN.length - 1 - d));
    const today = d === WEEK_PLAN.length - 1;
    const total = counts.reduce((a, b) => a + b, 0);
    let k = 0;
    counts.forEach((count, f) => {
      for (let i = 0; i < count; i++, k++) {
        // Earlier days: through the working day. Today: spread over what has passed of it
        const at = today ? day.getTime() + ((k + 1) / (total + 1)) * (now - day.getTime()) : day.getTime() + 9 * HOUR + k * 2 * HOUR;
        shippedAt.push({ at, factory: repos[f] });
      }
    });
  });
  shippedAt.sort((a, b) => a.at - b.at);
  const week = shippedAt.map(({ at, factory }, i): FakeRun => {
    const old = now - at > 24 * HOUR;
    return {
      ...seedRun(now, {
        n: 100 + i,
        factory,
        state: old && i % 3 !== 2 ? "done" : "in_review",
        title: SHIPPED_TITLES[i % SHIPPED_TITLES.length],
        ago: now - at,
        pr: 40 + i,
        pr_state: old ? (i % 7 === 3 ? "closed" : i % 3 === 2 ? "open" : "merged") : undefined,
        results: shippedResults(`Opened PR #${40 + i} with the evidence pack`, i % 9 === 4 ? "WARN" : "PASS"),
      }),
      seq: i + 1,
    };
  });
  const unfinished = w.runs.filter((r) => !r.pr_url).map((r) => ({ ...r, seq: (r.seq ?? r.issue_number) + week.length }));
  return { ...w, runs: [...unfinished, ...week.reverse()] };
}

/**
 * The Archive (#266): eleven archived runs (a page of ten, then one older), among them a
 * two-attempt chain, and one whose delete the backend refuses because its Sandbox is not
 * deleted yet. On the Floor: a cancelled run that can be archived, and a failed attempt whose
 * retry is still running, so its chain cannot be archived yet.
 */
export const ARCHIVE_SANDBOX_STILL_UP = "run_03mcp";
function archive(now: number): World {
  const w = prShipped(now);
  const archived = new Date(now - 2 * HOUR).toISOString();
  for (const run of w.runs) if (run.issue_number <= 9) run.archived_at = archived;
  const chain = [1, 2].map((attempt) => ({
    ...seedRun(now, {
      n: 20,
      factory: MCP,
      state: attempt === 1 ? "failed" : "needs_human",
      title: "OAuth instead of PATs",
      ago: (4 - attempt) * HOUR,
      attempt,
      summary: attempt === 1 ? "The token exchange failed" : "Stopped: the bundle check found a secret",
    }),
    run_id: `run_20mcp${attempt}`,
    // As live, each attempt is its own bay
    seq: 18 + attempt,
    parent_run_id: attempt === 2 ? "run_20mcp1" : null,
    archived_at: new Date(now - 30 * MIN).toISOString(),
  }));
  const retrying = [1, 2].map((attempt) => ({
    ...seedRun(now, { n: 22, factory: CONNECTOR, state: attempt === 1 ? "failed" : "running", title: "error codes", ago: attempt * MIN, attempt }),
    run_id: `run_22conn${attempt}`,
    seq: 21 + attempt,
    parent_run_id: attempt === 2 ? "run_22conn1" : null,
  }));
  const cancelled = seedRun(now, { n: 21, factory: CONNECTOR, state: "cancelled", title: "connector docs", ago: 20 * MIN });
  return {
    ...w,
    runs: [...retrying, cancelled, ...chain, ...w.runs],
    failures: {
      [`DELETE /api/runs/${ARCHIVE_SANDBOX_STILL_UP}`]: {
        status: 409,
        body: {
          detail:
            "This run's Sandbox isn't deleted yet. The worker deletes it while you're signed in with a code: try again in a few minutes.",
        },
      },
    },
  };
}

function errors(now: number): World {
  const w = runsInFlight(now);
  return {
    ...w,
    // The cards borrowed from needsApproval name its repos: the factories come with them (#269)
    factories: [CONNECTOR, MCP, SHARE],
    attention: needsApproval(now).attention.slice(0, 2),
    agent: agentFixture("errors", now),
    failures: {
      "GET /api/floor": { status: 503, body: { detail: "The run store is not answering." } },
      "GET /api/floor/stats": { status: 503, body: { detail: "The run store is not answering." } },
      "GET /api/runs": { status: 503, body: { detail: "The run store is not answering." } },
      "POST /api/a2ui/turn": { status: 502, body: { detail: "Couldn't finish that reply. Try again." } },
      "POST /api/proposals/3/approve": { status: 409, body: { detail: "Already decided." } },
      "POST /api/skills/publish-vendored": { status: 403, body: { error: { message: "Sign in with a code first." } } },
    },
    dropStreams: true,
  };
}

/**
 * Prefer same Sandbox when available (#290, #318): new runs join the owner's
 * `pf-box-1a2b3c4d5e` while it has room, each in its own folder, and never wait for it. Two runs
 * work in it (2 of 4 in use), and an earlier one that shipped from it keeps its link. Another
 * PartyFact Sandbox still holds one shipped run's open chat, so its Delete warns; a third is
 * stopped (its files kept).
 */
export const REUSED_BOX = "pf-box-1a2b3c4d5e";
export const STOPPED_BOX = "pf-box-9f8e7d6c5b";
export const CHAT_BOX = "pf-box-5e4d3c2b1a";

function reuseSandbox(now: number): World {
  const w = withConversation(connected(baseWorld(now)));
  const working: FakeRun = { ...seedRun(now, { n: 32, factory: CONNECTOR, state: "running", title: "check the User-Agent", ago: 4 * SEC }), box: REUSED_BOX };
  const joined: FakeRun = { ...seedRun(now, { n: 33, factory: CONNECTOR, state: "running", title: "retry on 429", ago: 2 * SEC }), box: REUSED_BOX };
  const earlier: FakeRun = {
    ...seedRun(now, {
      n: 31,
      factory: CONNECTOR,
      state: "in_review",
      title: "OAuth token refresh",
      ago: 40 * MIN,
      pr: 31,
      results: shippedResults("Opened PR #31 with the evidence pack"),
    }),
    box: REUSED_BOX,
  };
  const chatting: FakeRun = {
    ...seedRun(now, {
      n: 30,
      factory: CONNECTOR,
      state: "in_review",
      title: "paginate the list call",
      ago: 3 * HOUR,
      pr: 30,
      results: shippedResults("Opened PR #30 with the evidence pack"),
    }),
    box: CHAT_BOX,
  };
  return {
    ...w,
    factories: [CONNECTOR],
    runs: [working, joined, earlier, chatting],
    chats: { [chatting.run_id]: withHistory(chatting, seedChat(now, { openedAgo: 3 * HOUR })) },
    sandboxes: {
      mode: "reuse",
      selected: REUSED_BOX,
      boxes: [
        { name: REUSED_BOX, status: "ready", status_reason: null, state: "running", created_at: now - 2 * HOUR },
        { name: CHAT_BOX, status: "ready", status_reason: null, state: "running", created_at: now - 5 * HOUR },
        { name: STOPPED_BOX, status: "ready", status_reason: null, state: "stopped", created_at: now - 26 * HOUR },
      ],
    },
  };
}

/**
 * Open worker chats (#312): after their first task the workers stay up until the owner closes
 * them. Shipped with its chat open (two updates, the newest with two things that matter); no
 * changes with its chat open while the worker is mid-reply (Close asks first; a message waits);
 * a merged PR whose follow-up PR is held because the PR changed on GitHub; a working run whose
 * worker takes messages, and one still starting, which can't yet; and a chat the owner closed.
 */
function chatOpen(now: number): World {
  const w = withConversation(connected(baseWorld(now)));
  const omni = (n: number, state: "live" | "ended", ago = 0): RunView["omni_session"] => ({
    state,
    url: `https://${w.me.app_host}/omnigent/c/sess_${n}?o=7474`,
    ended_at: state === "ended" ? new Date(now - ago).toISOString() : null,
  });
  const at = (ago: number) => new Date(now - ago).toISOString();
  const shippedOpen: FakeRun = {
    ...seedRun(now, { n: 44, factory: CONNECTOR, state: "in_review", title: "retry on 429", ago: 25 * MIN, pr: 44, pr_state: "open", results: shippedResults("Opened PR #44 with the evidence pack") }),
    omni_session: omni(44, "live"),
  };
  const noChanges: FakeRun = {
    // As live (#313): a first task with no changes leaves the run needs_human while its chat is open
    ...seedRun(now, { n: 45, factory: MCP, state: "needs_human", title: "schema check on every tool", ago: 12 * MIN, summary: "Every tool's schema already matches the spec; nothing to change." }),
    omni_session: omni(45, "live"),
  };
  const merged: FakeRun = {
    ...seedRun(now, { n: 43, factory: CONNECTOR, state: "in_review", title: "pagination on list endpoints", ago: 2 * HOUR, pr: 40, pr_state: "merged", results: shippedResults("Opened PR #40 with the evidence pack") }),
    omni_session: omni(43, "live"),
  };
  const working: FakeRun = { ...seedRun(now, { n: 46, factory: SHARE, state: "running", title: "recipient token docs", ago: 6 * SEC }), omni_session: omni(46, "live") };
  const starting = seedRun(now, { n: 47, factory: CONNECTOR, state: "dispatched", title: "token refresh", ago: 2 * SEC });
  const closed: FakeRun = {
    ...seedRun(now, { n: 42, factory: MCP, state: "in_review", title: "OAuth instead of PATs", ago: 5 * HOUR, pr: 39, pr_state: "open", results: shippedResults("Opened PR #39 with the evidence pack") }),
    omni_session: omni(42, "ended", 3 * HOUR),
  };
  const message = (run: FakeRun, n: number, text: string, ago: number, state: "sent" | "delivered", came: CameIn = VIA_APP) => ({
    message_id: `msg_${n}`,
    run_id: run.run_id,
    text,
    sent_at: at(ago),
    state,
    reason: null,
    ...came,
  });
  const runs = [starting, working, noChanges, shippedOpen, merged, closed];
  const chats: Record<string, FakeChat> = {
    [shippedOpen.run_id]: seedChat(now, {
      openedAgo: 25 * MIN,
      // Sent by a coding agent through PartyFact's /mcp (#346)
      messages: [message(shippedOpen, 1, "Add a test for the 503 path too, and read the retry count from GENIE_RETRIES.", 9 * MIN, "delivered", viaMcp("Claude Code"))],
      reply: { text: "Added a test for the 503 path and moved the retry count into GENIE_RETRIES (default 3). All 24 tests pass, and I pushed it to the PR.", at: now - 3 * MIN },
      last_push_at: now - 3 * MIN,
      updates: [
        {
          at: at(3 * MIN),
          done: "Added retries to the Genie client. 3 files changed, tests pass.",
          you: "Set GENIE_RETRIES before merging.",
          matters: [
            { kind: "dependency", text: "Updates a dependency (httpx 0.27 -> 0.28)" },
            { kind: "migration", text: "Adds migration 191" },
          ],
        },
        { at: at(25 * MIN), done: "Retries 429 responses with backoff on every list call. 2 files changed, tests pass.", you: null, matters: [] },
      ],
    }),
    [noChanges.run_id]: seedChat(now, {
      openedAgo: 12 * MIN,
      busy: true,
      messages: [message(noChanges, 2, "Check the list_tables tool's schema too.", 40 * SEC, "sent")],
      reply: { text: "Every tool's schema already matches the spec, so there was nothing to change. Tell me if you want stricter checks.", at: now - 11 * MIN },
      plan: [
        { at: 5 * SEC, kind: "deliver", messageId: "msg_2" },
        { at: 14 * SEC, kind: "reply", text: "list_tables matches the spec too. Still nothing to change.", update: null },
      ],
    }),
    [merged.run_id]: seedChat(now, {
      openedAgo: 2 * HOUR,
      last_push_at: now - 50 * MIN,
      held: "The PR changed on GitHub. Ask the worker to pull it in.",
      follow_ups: [{ url: "https://github.com/acme/connector/pull/47", number: 47, state: "open" }],
      reply: { text: "Opened a follow-up PR for the cursor fix, since #40 is merged.", at: now - 50 * MIN },
      updates: [
        { at: at(50 * MIN), done: "Fixed the cursor on the last page, in follow-up PR #47.", you: null, matters: [{ kind: "deletion", text: "Deletes 2 files (legacy_pager.py, test_legacy_pager.py)" }] },
        { at: at(2 * HOUR), done: "Paginated every list endpoint. 4 files changed, tests pass.", you: "Check the page size against your API's limit.", matters: [] },
      ],
    }),
    [working.run_id]: seedChat(now, { state: "none", busy: true }),
    [starting.run_id]: seedChat(now, { state: "none", busy: null, blocked: "The worker is still starting." }),
    [closed.run_id]: seedChat(now, {
      state: "closed",
      openedAgo: 5 * HOUR,
      busy: null,
      closed_reason: "You closed the chat.",
      last_push_at: now - 4 * HOUR,
      updates: [{ at: at(5 * HOUR), done: "Replaced the PATs with the OAuth flow. 5 files changed, tests pass.", you: null, matters: [{ kind: "blocked_command", text: "A guardrail blocked 1 command" }] }],
    }),
  };
  return {
    ...w,
    factories: [CONNECTOR, MCP, SHARE],
    runs,
    chats: Object.fromEntries(runs.map((r) => [r.run_id, withHistory(r, chats[r.run_id])])),
  };
}

/** The world a scenario starts in, at `now`. */
/**
 * Open terminal (#349) on the labs build: every working run's worker pane. Its own Sandbox (its
 * worker mid-turn at first, for Take control's held input, #350);
 * two runs sharing the owner's reusable one (the shared-Sandbox notice); one starting that
 * attaches on its own when its session goes live; one reached by the direct path inside the
 * Sandbox; one whose relay can't reach Omni; and a headless one, which can't open a terminal.
 */
function openTerminal(now: number): World {
  const w = withConversation(connected(baseWorld(now)));
  const omni = (n: number, state: "starting" | "live" = "live"): RunView["omni_session"] => ({
    state,
    url: `https://${w.me.app_host}/omnigent/c/sess_${n}?o=7474`,
    ended_at: null,
  });
  // Mid-turn for its first 45 s: what the owner types in control is held until the turn ends (#350)
  const own: FakeRun = {
    ...seedRun(now, { n: 50, factory: CONNECTOR, state: "running", title: "check the User-Agent", ago: 3 * SEC }),
    omni_session: omni(50),
    terminal: { busyUntil: 45 * SEC },
  };
  const shared: FakeRun = {
    ...seedRun(now, { n: 51, factory: CONNECTOR, state: "running", title: "retry on 429", ago: 5 * SEC }),
    omni_session: omni(51),
    box: REUSED_BOX,
  };
  const neighbour: FakeRun = {
    ...seedRun(now, { n: 52, factory: MCP, state: "running", title: "OAuth instead of PATs", ago: 8 * SEC }),
    omni_session: omni(52),
    box: REUSED_BOX,
  };
  const starting: FakeRun = {
    ...seedRun(now, {
      n: 53,
      factory: SHARE,
      state: "dispatched",
      title: "recipient token docs",
      ago: 2 * SEC,
      script: [{ at: 6 * SEC, state: "running", omni_session: omni(53) }],
    }),
    omni_session: omni(53, "starting"),
  };
  const direct: FakeRun = {
    ...seedRun(now, { n: 54, factory: MCP, state: "running", title: "schema check on every tool", ago: 12 * SEC }),
    omni_session: omni(54),
    terminal: { direct: true },
  };
  const unreachable: FakeRun = {
    ...seedRun(now, { n: 55, factory: SHARE, state: "running", title: "share the sample tables", ago: 20 * SEC }),
    omni_session: omni(55),
    terminal: { refuse: 4502 },
  };
  // Headless: no Omni session, so no pane; the view says why the button can't open
  const headless = seedRun(now, { n: 56, factory: MCP, state: "running", title: "pagination on list endpoints", ago: 30 * SEC });
  return {
    ...w,
    runTerminal: true,
    factories: [CONNECTOR, MCP, SHARE],
    runs: [starting, own, shared, neighbour, direct, unreachable, headless],
    sandboxes: {
      mode: "reuse",
      selected: REUSED_BOX,
      boxes: [{ name: REUSED_BOX, status: "ready", status_reason: null, state: "running", created_at: now - 2 * HOUR }],
    },
  };
}

export function seedWorld(name: ScenarioName, now: number): World {
  switch (name) {
    case "firstRun":
      return {
        ...baseWorld(now),
        firstSession: true,
        attention: [{ kind: "getting_started", id: "getting_started", summary: "Connect GitHub, then ask the agent to validate a repo." }],
      };
    case "connecting":
      // Both device flows mid-flight, as after a reload while the owner is on GitHub and Databricks
      return {
        ...baseWorld(now),
        github: { configured: true, login: null, pollsUntilAuth: 2, flowId: "gh_flow_seed", expiresAt: now + FAKE_CODE_TTL.github },
        secureCode: { state: "signed_out", renewsUntil: null, flowId: "sc_flow_seed", expiresAt: now + FAKE_CODE_TTL.databricks, triesLeft: 3 },
      };
    case "runsInFlight":
      return runsInFlight(now);
    case "needsApproval":
      return needsApproval(now);
    case "prShipped":
      return prShipped(now);
    case "errors":
      return errors(now);
    case "multiRepo":
      return multiRepo(now);
    case "githubHeld":
      return githubHeld(now);
    case "githubNotSetUp": {
      // The DAB default (no GitHub client id): the owner cannot connect, and runs are held too
      const w = githubHeld(now);
      return { ...w, github: { ...w.github, configured: false } };
    }
    case "archive":
      return archive(now);
    case "reuseSandbox":
      return reuseSandbox(now);
    case "everySection":
      return everySection(now);
    case "statusWeek":
      return statusWeek(now);
    case "chatOpen":
      return chatOpen(now);
    case "openTerminal":
      return openTerminal(now);
    case "validations":
    case "validationWaits": {
      const w = baseWorld(now);
      return { ...w, me: { ...w.me, developer_mode: false }, validations: seedValidations(name === "validations" ? everyStage() : everyWait(now)) };
    }
  }
}
