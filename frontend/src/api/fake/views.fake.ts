import type {
  AgentView,
  ApprovalView,
  ConnectionsView,
  ConversationView,
  DeviceFlowView,
  EvidencePackView,
  RepoSummary,
  RunsView,
  RunView,
  TurnView,
} from "../views";
import { FAKE_CODES, type FakeRun, type World } from "./scenarios.fake";

/**
 * The Floorplan views (#198) composed from the fake's world, the way `backend/codaf/api/
 * floorplan.py` composes them from the database (project-knowhow/floorplan-contract-198.md).
 * One world serves both the legacy routes and these, so a write made through a legacy route
 * shows up in the next view read. `views.test.ts` checks every payload against
 * `shared/openapi.json`.
 *
 * Beyond today's backend: a running run's `sandbox.url` is filled (the backend sends null until
 * the Omni work lands, spec §7.2 gaps), so the run surface can draw the link's live state.
 */

const SHIPPED_PAGE = 10;
const ACTIVE = new Set(["queued", "dispatched", "running", "publishing", "awaiting_input", "paused_auth"]);
const TERMINAL = new Set(["in_review", "done", "failed", "cancelled", "closed_unmerged"]);

const iso = (ms: number) => new Date(ms).toISOString();

function factoryOf(world: World, run: { factory_id: string }) {
  return world.factories.find((f) => f.factory_id === run.factory_id);
}

function trackOf(repo: string): RunView["track"] {
  if (repo.includes("mcp")) return "mcpm";
  if (repo.includes("share")) return "delta_sharing";
  return "connected_isv";
}

function stageOf(run: FakeRun): RunView["stage"] {
  if (run.pr_url) return "shipped";
  if (run.state === "queued") return "queued";
  if (run.state === "dispatched") return "sandbox";
  if (run.state === "publishing") return "publishing";
  return "working";
}

function evidenceOf(results: unknown): EvidencePackView | null {
  const ev = (results as { evidence?: Record<string, never> } | undefined)?.evidence as
    | {
        status: string;
        title?: string;
        programme?: string;
        pwaf: { overall: "PASS" | "WARN" | "FAIL"; summary: { PASS: number; WARN: number; FAIL: number; SKIP: number } };
        user_agent: { found: boolean; hits_total: number };
        url_scan: { found: boolean; hits_total: number };
      }
    | undefined;
  if (!ev) return null;
  return {
    status: ev.status === "failed" ? "failed" : "built",
    reason: null,
    title: ev.title ?? null,
    track: null,
    programme: ev.programme ?? null,
    pr_url: null,
    pwaf: { overall: ev.pwaf.overall, summary: ev.pwaf.summary },
    user_agent: ev.user_agent,
    url_scan: ev.url_scan,
    build_report: "found",
    files: [],
    zip_url: null,
    stored_in: null,
  } satisfies EvidencePackView;
}

function needsYouOf(world: World, run: FakeRun): RunView["needs_you"] {
  const asks = world.attention.filter((i) => i.run_id === run.run_id);
  const pending = asks.flatMap((i) => (i.approvals ?? []).filter((c) => c.status === "pending"));
  if (pending.length) return { reason: "approval", approval_ids: pending.map((c) => `command:${c.request_id}`) };
  // As live: a run with blocked calls asks no question; once all are decided it waits to resume
  if (asks.some((i) => i.kind === "awaiting_input" && !(i.approvals ?? []).length)) {
    return { reason: "approval", approval_ids: [`question:${run.run_id}`] };
  }
  if (run.state === "paused_auth") return { reason: "sign_in", approval_ids: [] };
  // Only the latest attempt of a ticket asks: a run tried again is history
  const retried = world.runs.some(
    (r) => r.factory_id === run.factory_id && r.issue_number === run.issue_number && r.attempt > run.attempt
  );
  if (!retried && (run.state === "failed" || run.state === "needs_human")) return { reason: "stopped", approval_ids: [] };
  return null;
}

export function runView(world: World, run: FakeRun): RunView {
  const factory = factoryOf(world, run);
  const repo = factory?.config.repo ?? "unknown/repo";
  const last = Date.parse(run.last_event_at ?? "") || world.now;
  const created = last - 3 * 60_000;
  const results = run.results as
    | { judge_flags?: { tool: string | null; probability: number | null; blocked: boolean }[]; judge_blocked_total?: number }
    | undefined;
  const flags = results?.judge_flags ?? [];
  const queued = world.runs.filter((r) => r.state === "queued");
  const sandboxName = `pf-run-${run.issue_number}`;
  const sandbox: RunView["sandbox"] =
    run.state === "queued"
      ? null
      : TERMINAL.has(run.state)
        ? { name: sandboxName, state: "deleted", url: null, deleted_at: iso(last) }
        : {
            name: sandboxName,
            state: run.state === "dispatched" ? "starting" : "running",
            url: run.state === "dispatched" ? null : `https://${world.me.app_host}/sandboxes/${sandboxName}`,
            deleted_at: null,
          };
  const pr = run.pr_url?.match(/\/pull\/(\d+)/);
  return {
    run_id: run.run_id,
    seq: run.issue_number,
    repo,
    repo_url: `https://github.com/${repo}`,
    intent: run.title ?? factory?.config.intent ?? "",
    title: null,
    track: trackOf(repo),
    agent: factory?.config.harness === "codex" ? "codex" : "claude",
    state: run.state as RunView["state"],
    stage: stageOf(run),
    queue_position: run.state === "queued" ? queued.indexOf(run) + 1 : null,
    attempt: run.attempt,
    created_at: iso(created),
    started_at: run.state === "queued" ? null : iso(created + 10_000),
    ended_at: TERMINAL.has(run.state) ? iso(last) : null,
    last_event_at: run.last_event_at ?? null,
    event_count: run.events.length,
    sandbox,
    omni_session: null,
    trace_url: null,
    pr: pr && run.pr_url ? { url: run.pr_url, number: Number(pr[1]), state: null } : null,
    needs_you: needsYouOf(world, run),
    outcome: { summary: run.summary ?? null, reason: null },
    guardrails: {
      hook_denials_total: 0,
      judge_blocked_total: results?.judge_blocked_total ?? 0,
      judge_flagged_total: flags.filter((f) => !f.blocked).length,
      hook_denials: [],
      judge_flags: flags,
    },
    evidence: evidenceOf(run.results),
    can_cancel: ACTIVE.has(run.state),
    can_retry: run.state === "failed" || run.state === "needs_human",
  } satisfies RunView;
}

/** `GET /api/floor`: unfinished runs plus a page of Shipped, newest first. */
export function runsView(world: World, q: URLSearchParams): RunsView {
  const repo = q.get("repo");
  const all = world.runs
    .map((r) => runView(world, r))
    .filter((r) => !repo || r.repo === repo)
    .sort((a, b) => b.seq - a.seq);
  const shipped = all.filter((r) => r.pr !== null);
  const start = Number(q.get("shipped_cursor") ?? 0) || 0;
  const page = shipped.slice(start, start + SHIPPED_PAGE);
  const runs = start > 0 ? page : [...all.filter((r) => r.pr === null), ...page].sort((a, b) => b.seq - a.seq);
  const repos = [...new Set(world.runs.map((r) => factoryOf(world, r)?.config.repo ?? "unknown/repo"))].map(
    (name): RepoSummary => {
      const mine = all.filter((r) => r.repo === name);
      const latest = mine.map((r) => r.last_event_at).filter(Boolean).sort().pop() ?? null;
      return {
        repo: name,
        repo_url: `https://github.com/${name}`,
        needs_you: mine.filter((r) => r.needs_you !== null).length,
        working: mine.filter((r) => r.pr === null && ACTIVE.has(r.state)).length,
        shipped: mine.filter((r) => r.pr !== null).length,
        last_event_at: latest,
      };
    }
  );
  return {
    runs,
    repos,
    shipped_total: shipped.length,
    shipped_cursor: start + SHIPPED_PAGE < shipped.length ? String(start + SHIPPED_PAGE) : null,
  } satisfies RunsView;
}

/** `GET /api/approvals`: every pending decision, in the contract's id scheme. */
export function approvalsView(world: World): ApprovalView[] {
  const base = (over: Partial<ApprovalView> & Pick<ApprovalView, "approval_id" | "kind">): ApprovalView => ({
    status: "pending",
    created_at: iso(world.now - 60_000),
    decided_at: null,
    run_id: null,
    seq: null,
    repo: null,
    actions: ["deny", "approve"],
    requires_hold: false,
    agent_text: null,
    proposal: null,
    command: null,
    tool_write: null,
    question: null,
    flag: null,
    receipt: null,
    ...over,
  });
  return world.attention.flatMap((item): ApprovalView[] => {
    const run = world.runs.find((r) => r.run_id === item.run_id);
    const factory = world.factories.find((f) => f.factory_id === (item.factory_id ?? run?.factory_id));
    const where = { run_id: run?.run_id ?? null, seq: run?.issue_number ?? null, repo: factory?.config.repo ?? null };
    const at = item.created_at ?? run?.last_event_at ?? iso(world.now);
    switch (item.kind) {
      case "proposed_run":
        return [
          base({
            approval_id: `proposal:${item.intake_id}`,
            kind: "run_proposal",
            created_at: at,
            repo: factory?.config.repo ?? null,
            agent_text: item.summary ?? null,
            proposal: {
              runs: (item.tickets ?? []).map((t) => ({
                repo: factory?.config.repo ?? "unknown/repo",
                intent: t.title,
                agent: factory?.config.harness === "codex" ? "codex" : "claude",
                title: t.title,
                issue_number: t.issue_number,
                body_hash: t.body_hash,
                paths: t.paths,
                depends_on: t.depends_on,
                est_usd: t.est_usd,
                issue_url: t.issue_url ?? null,
              })),
              unknown_issues: item.unknown_issues ?? [],
            },
          }),
        ];
      case "awaiting_input": {
        const calls = (item.approvals ?? []).filter((c) => c.status === "pending");
        // Every blocked call decided: the run waits to resume, there is no question to answer
        if ((item.approvals ?? []).length > 0 && calls.length === 0) return [];
        if (calls.length === 0) {
          return [
            base({
              approval_id: `question:${item.run_id}`,
              kind: "question",
              created_at: at,
              ...where,
              actions: ["answer"],
              question: { text: item.question ?? "" },
            }),
          ];
        }
        return calls.map((c) =>
          base({
            approval_id: `command:${c.request_id}`,
            kind: "command",
            created_at: at,
            ...where,
            actions: c.approvable ? ["deny", "approve"] : ["deny"],
            requires_hold: c.approvable,
            agent_text: c.reason ?? null,
            command: {
              tool: c.tool,
              command: c.command,
              command_sha256: c.command_sha256,
              approvable: c.approvable,
              not_approvable_reason: c.not_approvable_reason ?? null,
            },
          })
        );
      }
      case "mcp_write_approval":
        return [
          base({
            approval_id: `tool_write:${item.approval_id}`,
            kind: "tool_write",
            tool_write: {
              tool_name: item.tool_name ?? "",
              // As live: indented JSON
              arguments_preview: JSON.stringify(item.args_json ?? {}, null, 2),
              arguments_sha256: item.args_sha256 ?? "",
              mcp_service: item.mcp_service ?? null,
            },
            actions: item.mcp_service ? ["deny", "approve"] : ["deny"],
          }),
        ];
      case "injection": {
        const top = item.top?.[0];
        return [
          base({
            approval_id: `flag:${item.run_id}`,
            kind: "flagged_content",
            created_at: at,
            ...where,
            actions: [],
            flag: { source: top?.tool ?? null, probability: top?.probability ?? null, blocked: top?.blocked ?? false },
          }),
        ];
      }
      default:
        return [];
    }
  });
}

/** `GET /api/connections`: both sign-ins in the contract's states. */
export function connectionsView(world: World): ConnectionsView {
  const sc = world.secureCode;
  const background =
    sc.state === "signed_in" ? "on" : sc.state === "sign_in_again" ? "expired" : sc.state === "unavailable" ? "unavailable" : "off";
  // Beyond today's backend (its flows are private to the sign-in services, so it sends null):
  // a flow still in progress is reported, as the contract allows, so a reload can pick it up.
  const live = (flowId: string | null, expiresAt: number | null | undefined) =>
    flowId !== null && expiresAt != null && world.now < expiresAt;
  const githubFlow: DeviceFlowView | null =
    !world.github.login && live(world.github.flowId, world.github.expiresAt)
      ? {
          flow_id: world.github.flowId!,
          user_code: FAKE_CODES.github,
          verification_uri: "https://github.com/login/device",
          expires_at: iso(world.github.expiresAt!),
          step: "waiting",
          error: null,
        }
      : null;
  const databricksFlow: DeviceFlowView | null = live(sc.flowId, sc.expiresAt)
    ? {
        flow_id: sc.flowId!,
        user_code: FAKE_CODES.databricks,
        verification_uri: `https://${world.me.app_host}/oidc/v1/device`,
        expires_at: iso(sc.expiresAt!),
        step: "enter_confirmation",
        error: null,
      }
    : null;
  const github = !world.github.configured
    ? "not_set_up"
    : world.github.login
      ? "connected"
      : githubFlow
        ? "pending"
        : "disconnected";
  return {
    owner: { user_name: world.me.owner_user, display_name: null },
    workspace_host: world.me.app_host,
    allowed_link_hosts: ["github.com", world.me.app_host],
    dev_mode: world.me.dev_mode,
    databricks: {
      background: {
        state: background,
        expires_at: sc.renewsUntil ? iso(sc.renewsUntil * 1000) : null,
        unavailable_reason: background === "unavailable" ? "Device code sign-in is off on this workspace." : null,
      },
      flow: databricksFlow,
    },
    github: { state: github, login: world.github.login, flow: githubFlow },
    missing_tools: Object.values(world.setup.tools)
      .filter((t) => t.required && !t.installed)
      .map((t) => t.binary),
    ready_for_runs: background === "on" && github === "connected",
  } satisfies ConnectionsView;
}

/** `GET /api/agent`: skills, the built-in switch, the worker and what the agent has learned. */
export function agentView(world: World): AgentView {
  const page = world.skills;
  const where = page.settings ? `${page.settings.catalog}.${page.settings.schema}` : null;
  const blocked = !page.signed_in
    ? "Sign in with a code first."
    : !page.settings
      ? "Choose where skills are stored first."
      : null;
  return {
    agent: { ready: true, not_ready_reason: null, model: null },
    skills: (page.published ?? []).map((s) => ({
      skill_id: s.full_name,
      name: s.bundle_name ?? s.full_name.split(".").pop() ?? s.full_name,
      description: s.description ?? "",
      source: s.full_name.includes("databricks") ? "builtin_databricks" : "builtin_partner",
      status: "in_use",
      status_reason: null,
      can_remove: false,
    })),
    builtin: {
      state: page.vendored.running ? "turning_on" : page.vendored.status === "published" ? "on" : "off",
      count: 57,
      can_turn_on: blocked === null && page.vendored.status !== "published",
      blocked_reason: blocked,
      destination: where,
    },
    skills_location: {
      catalog: page.settings?.catalog ?? null,
      schema: page.settings?.schema ?? null,
      can_write: page.signed_in,
      blocked_reason: page.signed_in ? null : "Sign in with a code first.",
    },
    pending_skills: [],
    worker: {
      paused: world.worker.paused,
      online: world.worker.online,
      last_seen_at:
        world.worker.heartbeat_age_seconds === null ? null : iso(world.now - world.worker.heartbeat_age_seconds * 1000),
    },
    preferences: world.preferences.map((p) => ({
      preference_id: p.pref_id,
      text: p.value_text,
      origin: p.source_type === "auto_distilled" ? "learned" : "suggested_in_chat",
      origin_text: p.raw_signal,
      scope_repo: null,
      status: p.status === "active" ? "active" : p.status === "quarantined" ? "suggested" : "replaced",
    })),
  } satisfies AgentView;
}

/** `GET /api/conversation`: the newest conversation, as owner and agent turns. */
export function conversationView(world: World): ConversationView {
  const latest = world.conversations[0];
  const detail = latest ? world.details[latest.conversation_id] : undefined;
  const at = latest?.updated_at ?? iso(world.now);
  const turns = (detail?.turns ?? []).flatMap((t): TurnView[] => {
    const common = { created_at: at, activity: null, started_at: null, error: null, approval_ids: [], run_ids: [] };
    return [
      { ...common, turn_id: `${t.surface_id}:owner`, role: "owner", text: t.prompt ?? "", surface: null, status: "done" },
      {
        ...common,
        turn_id: t.surface_id,
        role: "agent",
        text: null,
        surface: t.envelope as unknown as Record<string, unknown>,
        status: "done",
      },
    ];
  });
  return {
    conversation_id: latest?.conversation_id ?? null,
    turns,
    older_cursor: null,
    in_flight_turn_id: null,
  } satisfies ConversationView;
}
