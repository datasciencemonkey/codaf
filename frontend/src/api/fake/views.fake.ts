import type {
  ApprovalView,
  ConnectionsView,
  DeviceFlowView,
  EvidencePackView,
  FloorStatsView,
  RepoSummary,
  RunsView,
  RunView,
} from "../views";
import { FAKE_CODES, type FakeRun, type World } from "./scenarios.fake";
import { reusableLink } from "./sandboxes.fake";
import { fakeTerminalView } from "./terminal.fake";
import { chatLive, chatView, updatesOf } from "./chat.fake";
import { VIA_APP } from "./via.fake";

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
/** As live (`_trusted_repo_base`): a link only for an owner/name repo, never for one kept as a URL. */
const repoUrl = (repo: string) => (/^[\w.-]+\/[\w.-]+$/.test(repo) ? `https://github.com/${repo}` : null);
/** Finished: shipped, stopped, cancelled or failed (`run_archive.ARCHIVABLE_STATES`, #266). */
export const ARCHIVABLE = new Set(["in_review", "done", "needs_human", "closed_unmerged", "cancelled", "failed"]);

/** The attempt chain (#266): every run of `run`'s ticket, oldest attempt first. */
export function chainOf(world: World, run: FakeRun): FakeRun[] {
  return world.runs
    .filter((r) => r.factory_id === run.factory_id && r.issue_number === run.issue_number)
    .sort((a, b) => a.attempt - b.attempt);
}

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

/** A run's wall clock (`FactoryConfig.wall_clock_limit_minutes`' default), in seconds. */
const WALL_CLOCK_S = 240 * 60;

/**
 * Gate #6, the auth runway: the worker starts no queued run while the secure-code sign-in is gone,
 * or ends sooner than a run could finish (`floorplan._short_runway`, #278).
 */
export function signInHolds(world: World): boolean {
  const sc = world.secureCode;
  if (sc.state !== "signed_in") return true;
  return sc.renewsUntil !== null && sc.renewsUntil - world.now / 1000 < WALL_CLOCK_S;
}

function needsYouOf(world: World, run: FakeRun): RunView["needs_you"] {
  const asks = world.attention.filter((i) => i.run_id === run.run_id);
  const pending = asks.flatMap((i) => (i.approvals ?? []).filter((c) => c.status === "pending"));
  if (pending.length) return { reason: "approval", approval_ids: pending.map((c) => `command:${c.request_id}`) };
  // As live: a run with blocked calls asks no question; once all are decided it waits to resume
  if (!world.answered.includes(run.run_id) && asks.some((i) => i.kind === "awaiting_input" && !(i.approvals ?? []).length)) {
    return { reason: "approval", approval_ids: [`question:${run.run_id}`] };
  }
  if (run.state === "paused_auth") return { reason: "sign_in", approval_ids: [] };
  // Only the latest attempt of a ticket asks: a run tried again is history
  const retried = world.runs.some(
    (r) => r.factory_id === run.factory_id && r.issue_number === run.issue_number && r.attempt > run.attempt
  );
  // As live (#258): the worker starts no queued run while GitHub is not connected
  if (!retried && run.state === "queued" && !world.github.login) return { reason: "connect_github", approval_ids: [] };
  // As live (#272, #278): Gate #6 holds it signed out, or with less sign-in left than its wall clock
  if (!retried && run.state === "queued" && signInHolds(world)) return { reason: "sign_in", approval_ids: [] };
  if (!retried && (run.state === "failed" || run.state === "needs_human")) return { reason: "stopped", approval_ids: [] };
  return null;
}

/**
 * Why a queued run has not started (`RunView.held_reason`, #302), in the backend's own words
 * (`gate/holds.py`). Only the latest attempt of a queued, unarchived run has one; the install's
 * holds agree with `needs_you`, then the worker's pause, then a Gate hold the scenario seeded.
 */
function heldReasonOf(world: World, run: FakeRun, needs: RunView["needs_you"]): RunView["held_reason"] {
  if (run.state !== "queued" || run.archived_at) return null;
  if (needs?.reason === "connect_github") {
    return {
      check: "connect_github",
      caption: world.github.configured
        ? "Connect GitHub so this run can start: every run ends in a pull request."
        : "GitHub isn't set up on this app, so this run can't start.",
    };
  }
  if (needs?.reason === "sign_in") {
    const left = world.secureCode.state === "signed_in" && world.secureCode.renewsUntil !== null ? world.secureCode.renewsUntil - world.now / 1000 : null;
    return {
      check: "auth_runway",
      caption:
        left === null
          ? "Sign in to Databricks so this run can start."
          : `Sign in again so this run can start: your Databricks sign-in ends in ${Math.floor(left / 3600)} h ${Math.floor((left % 3600) / 60)} min, before this run's 4 h time limit.`,
    };
  }
  if (world.worker.paused) return { check: "paused", caption: "Runs are paused, so this one waits. Resume runs to start it." };
  // No run waits for the owner's shared Sandbox any more (#312, #318): with no room in it, a run
  // gets its own, so the fake has no `reusable_sandbox` hold
  return run.held_reason ?? null;
}

export function runView(world: World, run: FakeRun): RunView {
  const view = withoutTerminal(world, run);
  return { ...view, terminal: fakeTerminalView(world, run, view) } satisfies RunView;
}

/** Everything but Open terminal's offer (#348), which `terminal.fake.ts` reads it from. */
function withoutTerminal(world: World, run: FakeRun): Omit<RunView, "terminal"> {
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
  // An open chat keeps its worker's Sandbox up past the run's end (#312)
  const ended = TERMINAL.has(run.state) && !chatLive(world, run);
  const sandbox: RunView["sandbox"] =
    run.state === "queued"
      ? null
      : (reusableLink(world, run, ended) ??
        (ended
          ? { name: sandboxName, state: "deleted", url: null, deleted_at: iso(last), reusable: false }
          : {
              name: sandboxName,
              state: run.state === "dispatched" ? "starting" : "running",
              url: run.state === "dispatched" ? null : `https://${world.me.app_host}/sandboxes/${sandboxName}`,
              deleted_at: null,
              reusable: false,
            }));
  const pr = run.pr_url?.match(/\/pull\/(\d+)/);
  const chain = chainOf(world, run);
  const archived = Boolean(run.archived_at);
  // Archived (#266): it needs nothing from the owner and is restored, not retried
  const needs = archived ? null : needsYouOf(world, run);
  return {
    run_id: run.run_id,
    seq: run.seq ?? run.issue_number,
    repo,
    repo_url: repoUrl(repo),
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
    omni_session: run.omni_session ?? null,
    trace_url: null,
    pr: pr && run.pr_url ? { url: run.pr_url, number: Number(pr[1]), state: run.pr_state ?? null } : null,
    needs_you: needs,
    held_reason: heldReasonOf(world, run, needs),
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
    // As live (#313): "Close the run's chat first."
    can_retry: !archived && (run.state === "failed" || run.state === "needs_human") && !chatLive(world, run),
    archived_at: run.archived_at ?? null,
    can_archive: !archived && chain.every((r) => ARCHIVABLE.has(r.state)),
    chain_run_ids: chain.map((r) => r.run_id),
    parent_run_id: run.parent_run_id ?? null,
    waiting_for_sandbox: null,
    chat: chatView(world, run),
    updates: updatesOf(world, run),
  } satisfies Omit<RunView, "terminal">;
}

/** `GET /api/floor`: unfinished runs plus a page of Shipped, newest first. */
export function runsView(world: World, q: URLSearchParams): RunsView {
  const repo = q.get("repo");
  // #266: archived runs are on the Archive page only, out of every count here
  const live = world.runs.filter((r) => !r.archived_at);
  const all = live
    .map((r) => runView(world, r))
    .filter((r) => !repo || r.repo === repo)
    .sort((a, b) => b.seq - a.seq);
  const shipped = all.filter((r) => r.pr !== null);
  const start = Number(q.get("shipped_cursor") ?? 0) || 0;
  const page = shipped.slice(start, start + SHIPPED_PAGE);
  const runs = start > 0 ? page : [...all.filter((r) => r.pr === null), ...page].sort((a, b) => b.seq - a.seq);
  const repos = [...new Set(live.map((r) => factoryOf(world, r)?.config.repo ?? "unknown/repo"))].map(
    (name): RepoSummary => {
      const mine = all.filter((r) => r.repo === name);
      const latest = mine.map((r) => r.last_event_at).filter(Boolean).sort().pop() ?? null;
      return {
        repo: name,
        repo_url: repoUrl(name),
        needs_you: mine.filter((r) => r.needs_you !== null).length,
        // As live: a run that needs the owner counts there, not here
        working: mine.filter((r) => r.pr === null && ACTIVE.has(r.state) && r.needs_you === null).length,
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
    archived_total: world.runs.length - live.length,
  } satisfies RunsView;
}

/**
 * `GET /api/floor/stats` (#312): the sections now and the runs shipped on each of the last seven
 * days, for the Floor and each repo, counted from the same runs as `GET /api/floor`. A day is a
 * day on the asker's clock (`?utc_offset_minutes=`); an archived run still counts on the day it
 * shipped.
 */
export function floorStatsView(world: World, q: URLSearchParams): FloorStatsView {
  const DAY = 86_400_000;
  const offset = Number(q.get("utc_offset_minutes") ?? 0) || 0;
  const dayOf = (ms: number) => Math.floor((ms + offset * 60_000) / DAY);
  const today = dayOf(world.now);
  const days = Array.from({ length: 7 }, (_, i) => today - 6 + i);
  const rows = world.runs.map((r) => ({ view: runView(world, r), archived: Boolean(r.archived_at) }));
  const counts = (mine: typeof rows) => {
    const live = mine.filter((r) => !r.archived).map((r) => r.view);
    // Done as live (`floorplan._SHIPPED`): in review or done, with its pull request
    const shipped = mine.flatMap((r) =>
      r.view.pr !== null && r.view.ended_at && (r.view.state === "in_review" || r.view.state === "done") ? [dayOf(Date.parse(r.view.ended_at))] : []
    );
    const perDay = days.map((d) => ({ day: new Date(d * DAY).toISOString().slice(0, 10), done: shipped.filter((s) => s === d).length }));
    return {
      // As the Floor's own repo counts: a run that needs the owner counts there, not here
      in_work: live.filter((v) => v.pr === null && ACTIVE.has(v.state) && v.needs_you === null).length,
      needs_you: live.filter((v) => v.needs_you !== null).length,
      done_today: perDay[perDay.length - 1].done,
      done_per_day: perDay,
    };
  };
  const repos = [...new Set(rows.map((r) => r.view.repo))]
    .sort()
    .map((repo) => {
      const mine = rows.filter((r) => r.view.repo === repo);
      return { repo, onFloor: mine.some((r) => !r.archived), ...counts(mine) };
    })
    .filter((r) => r.onFloor || r.done_per_day.some((d) => d.done > 0))
    .map(({ onFloor: _onFloor, ...r }) => r);
  return {
    ...counts(rows),
    as_of: iso(world.now),
    utc_offset_minutes: offset,
    repos,
  } satisfies FloorStatsView;
}

/** How long the list keeps the owner's decisions, and how many (`floorplan.DECIDED_*`). */
const DECIDED_WINDOW_MS = 24 * 3_600_000;
const DECIDED_LIMIT = 50;

/**
 * `GET /api/approvals`: every pending decision, in the contract's id scheme, plus the owner's
 * own decisions of the last 24 h (newest 50) with their receipts (#220).
 */
export function approvalsView(world: World): ApprovalView[] {
  const decided = world.decisions
    .filter((a) => world.now - Date.parse(a.decided_at ?? "") < DECIDED_WINDOW_MS)
    .slice(-DECIDED_LIMIT);
  return [...pendingApprovals(world), ...decided];
}

/** `GET /api/approvals/{id}`: pending, or the owner's decision at any time; null is a 404. */
export function approvalLookup(world: World, approvalId: string): ApprovalView | null {
  return (
    pendingApprovals(world).find((a) => a.approval_id === approvalId) ??
    [...world.decisions].reverse().find((a) => a.approval_id === approvalId) ??
    null
  );
}

function pendingApprovals(world: World): ApprovalView[] {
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
    const where = { run_id: run?.run_id ?? null, seq: run ? (run.seq ?? run.issue_number) : null, repo: factory?.config.repo ?? null };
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
              ...((item.intake_id !== undefined && world.proposalVia?.[item.intake_id]) || VIA_APP),
            },
          }),
        ];
      case "awaiting_input": {
        const calls = (item.approvals ?? []).filter((c) => c.status === "pending");
        // Every blocked call decided: the run waits to resume, there is no question to answer
        if ((item.approvals ?? []).length > 0 && calls.length === 0) return [];
        if (calls.length === 0) {
          // As live since #220: an answered question is decided, no longer pending
          if (world.answered.includes(item.run_id ?? "")) return [];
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
            actions: ["dismiss"],
            flag: {
              source: top?.tool ?? null,
              probability: top?.probability ?? null,
              blocked: top?.blocked ?? false,
              results_event_id: world.flagEvents[item.run_id ?? ""] ?? null,
            },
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

