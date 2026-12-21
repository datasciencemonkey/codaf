import type { AttentionItem, FactorySummary, RunSummary } from "../api/types";
import { isUrgentAttention } from "../hooks/useAttentionTitle";
import { parseRunResults } from "../runs/RunResults";

/**
 * Today's runs and attention items, sorted into the Floor's sections (spec §2.3): Needs you,
 * Working, Shipped and Stopped. Pure. Repo and agent still come from the run's factory until
 * the contract puts them on the run (`RunView.repo`, `RunView.agent`, spec §7.2).
 */
export type Agent = "claude" | "codex";

export interface FloorRun {
  run: RunSummary;
  /** The bay number: two or more digits (the run's issue number until `RunView.seq`). */
  bay: string;
  repo: string | null;
  agent: Agent | null;
  /** PASS / WARN / FAIL of a shipped run's evidence pack, when it has one. */
  verdict: "PASS" | "WARN" | "FAIL" | null;
}

export interface WaitingItem {
  item: AttentionItem;
  bay: string | null;
  repo: string | null;
  /** The card's question, in the product's words (§2.8). */
  title: string;
  /** One line of detail; `source` names who wrote it when it is untrusted text. */
  detail: string | null;
  source: "agent" | "issue" | null;
  at: string | null;
}

export interface FloorModel {
  waiting: WaitingItem[];
  working: FloorRun[];
  shipped: FloorRun[];
  stopped: FloorRun[];
  queued: number;
}

export const WORKING_STATES: ReadonlySet<string> = new Set([
  "queued",
  "dispatched",
  "running",
  "publishing",
  "awaiting_input",
  "needs_human",
  "paused_auth",
]);
const SHIPPED_STATES: ReadonlySet<string> = new Set(["in_review", "done"]);

export const bayNumber = (n: number) => String(n).padStart(2, "0");

function byLatest<T>(at: (x: T) => string | null | undefined) {
  return (a: T, b: T) => (Date.parse(at(b) ?? "") || 0) - (Date.parse(at(a) ?? "") || 0);
}

function waitingCopy(item: AttentionItem): Pick<WaitingItem, "title" | "detail" | "source"> {
  switch (item.kind) {
    case "ticket_approval":
      return { title: "Approve this run?", detail: item.title ?? null, source: "issue" };
    case "proposed_run": {
      const first = item.tickets?.[0];
      const more = (item.tickets?.length ?? 0) > 1 ? ` and ${item.tickets!.length - 1} more` : "";
      return { title: "Approve this run?", detail: first ? `${first.title}${more}` : null, source: "agent" };
    }
    case "awaiting_input": {
      const call = item.approvals?.find((c) => c.status === "pending");
      if (call) return { title: "Allow this command?", detail: `$ ${call.command}`, source: "agent" };
      return { title: "The agent asks:", detail: item.question ?? null, source: "agent" };
    }
    case "mcp_write_approval":
      return { title: "Allow this change?", detail: item.tool_name ?? null, source: "agent" };
    case "injection": {
      const blocked = item.blocked_total ?? 0;
      const flagged = item.flagged_total ?? 0;
      return { title: "Review flagged content", detail: `${blocked} blocked · ${flagged} flagged`, source: null };
    }
    case "failed":
      return { title: "Run stopped", detail: item.summary ?? null, source: "agent" };
    case "needs_human":
      return { title: "The run needs you", detail: item.summary ?? null, source: "agent" };
    case "paused_auth":
      return { title: "Sign in again to keep this run going", detail: null, source: null };
    case "in_review":
      return { title: "Pull request ready for review", detail: item.title ?? null, source: "issue" };
    case "stale_heartbeat":
      return { title: "Runs aren't being picked up", detail: item.summary ?? null, source: null };
    case "auth_warning":
      return { title: "A sign-in needs you", detail: item.summary ?? null, source: null };
    default:
      return { title: item.title ?? "Needs you", detail: item.summary ?? null, source: "agent" };
  }
}

export function floorModel(
  runs: readonly RunSummary[],
  factories: readonly FactorySummary[],
  attention: readonly AttentionItem[]
): FloorModel {
  const factoryOf = new Map(factories.map((f) => [f.factory_id, f]));
  const runOf = new Map(runs.map((r) => [r.run_id, r]));

  const toFloorRun = (run: RunSummary): FloorRun => {
    const factory = factoryOf.get(run.factory_id);
    const harness = factory?.config.harness;
    const overall = parseRunResults(run.results, run.run_id)?.evidence?.pwaf.overall ?? null;
    return {
      run,
      bay: bayNumber(run.issue_number),
      repo: factory?.config.repo ?? null,
      agent: harness === "codex" ? "codex" : harness === "claude" ? "claude" : null,
      verdict: overall,
    };
  };

  const waiting = attention.filter(isUrgentAttention).map((item): WaitingItem => {
    const run = item.run_id ? runOf.get(item.run_id) : undefined;
    const factory = factoryOf.get(item.factory_id ?? run?.factory_id ?? "");
    const issue = run?.issue_number ?? item.issue_number ?? item.tickets?.[0]?.issue_number;
    return {
      item,
      bay: issue === undefined ? null : bayNumber(issue),
      repo: factory?.config.repo ?? null,
      at: item.created_at ?? item.last_seen ?? run?.last_event_at ?? null,
      ...waitingCopy(item),
    };
  });

  const working = runs.filter((r) => WORKING_STATES.has(r.state)).map(toFloorRun);
  const shipped = runs
    .filter((r) => SHIPPED_STATES.has(r.state) && r.pr_url)
    .sort(byLatest((r) => r.last_event_at))
    .map(toFloorRun);
  // Stopped runs the queue already lists sit in Needs you, not here
  const listed = new Set(waiting.map((w) => w.item.run_id).filter(Boolean));
  const stopped = runs
    .filter((r) => !WORKING_STATES.has(r.state) && !(SHIPPED_STATES.has(r.state) && r.pr_url))
    .filter((r) => !listed.has(r.run_id))
    .map(toFloorRun);

  return {
    waiting,
    working,
    shipped,
    stopped,
    queued: runs.filter((r) => r.state === "queued").length,
  };
}
