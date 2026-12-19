import { useMemo, useState } from "react";
import { isAllowedOpenUrl } from "../a2ui/A2UISurface";
// Also brings in runResults.styles.css: injection cards reuse the judge pill styles
import { judgeCounts, judgeScore, openSecureCodeSignIn, type JudgeFlag } from "../runs/RunResults";
import { AlertIcon, CheckIcon, CloseIcon, ShieldIcon } from "./Icons";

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

const KNOWN_KINDS: ReadonlySet<string> = new Set<KnownAttentionKind>([
  "needs_human",
  "awaiting_input",
  "in_review",
  "paused_auth",
  "failed",
  "ticket_approval",
  "mcp_write_approval",
  "auth_warning",
  "stale_heartbeat",
  "getting_started",
  "injection",
  "proposed_run",
]);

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

type FilterKey = "all" | "questions" | "tickets" | "mcp" | "judge" | "runs";
type BucketKey = Exclude<FilterKey, "all">;

/** Every item lands in exactly one bucket, so the filter counts always add up to All. */
function bucketOf(kind: string): BucketKey {
  if (kind === "awaiting_input") return "questions";
  if (kind === "ticket_approval" || kind === "proposed_run") return "tickets";
  if (kind === "mcp_write_approval") return "mcp";
  if (kind === "injection") return "judge";
  // Runs, worker and auth health, first-run guidance, and any kind this build does not know
  return "runs";
}

/** Mirrors `_humanize_age` in backend/codaf/api/attention.py. */
function formatAge(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 2 * 3600) return `${Math.floor(s / 60)} min`;
  if (s < 2 * 86400) return `${Math.floor(s / 3600)} h`;
  return `${Math.floor(s / 86400)} days`;
}

function heartbeatSummary(item: AttentionItem): string {
  if (item.summary) return item.summary;
  const age = typeof item.age_seconds === "number" ? `${formatAge(item.age_seconds)} old` : "stale";
  return `Factory worker heartbeat is ${age} — queued runs will not start`;
}

function formatLastSeen(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso;
  return at.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function failedSummary(item: AttentionItem): string {
  if (item.summary) return item.summary;
  const which = typeof item.attempt === "number" ? `Attempt ${item.attempt}` : "This run";
  return `${which} failed without a summary. Inspect the stream to see why.`;
}

function articleClass(item: AttentionItem): string {
  if (item.kind === "awaiting_input" || item.kind === "proposed_run") return "codaf-untrusted";
  if (item.kind === "injection") {
    return `codaf-item codaf-rr-judge ${(item.blocked_total ?? 0) > 0 ? "is-blocked" : "is-flagged"}`;
  }
  return "codaf-item";
}

/** One run's injection-judge activity: counts, the top entries and a link to the run card. */
function InjectionCard({
  item,
  onInspectRun,
}: {
  item: AttentionItem;
  onInspectRun?: (runId: string) => void;
}) {
  const blockedTotal = item.blocked_total ?? 0;
  const total = blockedTotal + (item.flagged_total ?? 0);
  const top = item.top ?? [];
  const more = total - top.length;
  const anyBlocked = blockedTotal > 0;
  return (
    <>
      <div className="codaf-item-row">
        <div className="codaf-item-title-group">
          <span className="codaf-rr-pill">{anyBlocked ? "Blocked" : "Flagged, not blocked"}</span>
          <strong>
            {item.factory_id} #{item.issue_number} ({item.run_id ?? item.id})
          </strong>
        </div>
        {item.run_id && (
          <button type="button" onClick={() => onInspectRun?.(item.run_id!)}>
            Open run
          </button>
        )}
      </div>
      <p className="codaf-rr-counts codaf-tabular">{judgeCounts(blockedTotal, total)}</p>
      <ul className="codaf-rr-list">
        {top.map((f, i) => (
          // The tool name is agent-written: a React text node only, never markup or a link
          <li
            key={i}
            className={`codaf-rr-item codaf-rr-judge ${f.blocked ? "is-blocked" : "is-flagged"}`}
            data-testid="attention-injection-entry"
          >
            <span className="codaf-rr-judge-row">
              <span className="codaf-rr-pill">{f.blocked ? "Blocked" : "Flagged, not blocked"}</span>
              <span className="codaf-rr-item-meta">
                {f.tool || "unknown tool"}
                {typeof f.probability === "number" ? ` · score ${judgeScore(f.probability)}` : ""}
              </span>
            </span>
          </li>
        ))}
      </ul>
      {more > 0 && <p className="codaf-rr-more">+ {more} more: open the run</p>}
      <span className="codaf-rr-judge-note">
        {anyBlocked
          ? "The injection judge blocked tool output; the agent was told not to act on it."
          : "Not blocked: the tool output reached the agent with an untrusted-content warning."}
      </span>
      <span className="codaf-muted">
        Guardrail activity: convenience copy from the run folder, not an audit record.
      </span>
    </>
  );
}

function textSize(text: string): string {
  const lines = text.split("\n").length;
  const bytes = new TextEncoder().encode(text).length;
  return `${lines} ${lines === 1 ? "line" : "lines"} · ${bytes} bytes`;
}

function blockedStatus(call: BlockedCall): { label: string; className: string } {
  if (call.status === "approved") return { label: "Approved", className: "codaf-pill is-ok" };
  if (call.status === "rejected") return { label: "Rejected", className: "codaf-pill is-stopped" };
  if (!call.approvable) return { label: "Never approvable", className: "codaf-pill is-err" };
  return { label: "Waiting for you", className: "codaf-pill is-drafted" };
}

/** Calls PartyFact's guard blocked in an attempt (#191, spec §9.5): approve or reject each. */
function BlockedCallsCard({
  item,
  stepUp,
  onApprove,
  onReject,
}: {
  item: AttentionItem;
  stepUp: string;
  onApprove?: (item: AttentionItem, call: BlockedCall) => void;
  onReject?: (item: AttentionItem, call: BlockedCall, note: string) => void;
}) {
  const [notes, setNotes] = useState<Record<number, string>>({});
  const calls = item.approvals ?? [];
  return (
    <>
      <div role="alert" className="codaf-untrusted-head" data-testid="untrusted-agent-banner">
        <AlertIcon size={15} />
        <span>
          <strong>Untrusted Agent Commands</strong> — PartyFact&apos;s guard blocked these calls;
          plain text only (no formatting or links)
        </span>
        {item.factory_id && <span className="codaf-pill">{item.factory_id}</span>}
      </div>
      <span className="codaf-muted">
        {item.factory_id} #{item.issue_number} ({item.run_id ?? item.id}). Approving allows
        exactly this text, in the next attempt only. A rejected call stays blocked; your note goes
        to the agent.
      </span>
      {item.sign_in_required && (
        <div className="codaf-blocked-signin" data-testid="blocked-calls-sign-in">
          <span>
            Sign in with secure code to continue: the next attempt starts only with the
            secure-code sign-in.
          </span>
          <button type="button" onClick={openSecureCodeSignIn}>
            Sign in with secure code
          </button>
        </div>
      )}
      <ul className="codaf-proposal-list">
        {calls.map((call) => {
          const status = blockedStatus(call);
          const pending = call.status === "pending";
          return (
            // Agent-written text: React text nodes inside <pre>, never markup or a link
            <li key={call.request_id} className="codaf-blocked-call" data-testid="blocked-call">
              <span className="codaf-meta-strip">
                <span className={status.className}>{status.label}</span>
                <span className="codaf-pill codaf-mono">{call.tool}</span>
                <span className="codaf-pill codaf-mono" title={call.command_sha256}>
                  sha256 {call.command_sha256.slice(0, 12)}
                </span>
                {/* Blank lines or long runs of spaces could push part of a command out of
                    sight: the size says how much text the approval covers */}
                <span className="codaf-pill codaf-tabular" data-testid="blocked-call-size">
                  {textSize(call.command)}
                </span>
              </span>
              <pre className="codaf-plain-pre" data-testid="blocked-call-text">
                {call.command}
              </pre>
              {call.reason && (
                <span className="codaf-muted">Recorded reason (untrusted): {call.reason}</span>
              )}
              {!call.approvable && call.not_approvable_reason && (
                <span className="codaf-blocked-never">{call.not_approvable_reason}</span>
              )}
              {!pending && call.decision_note && (
                <span className="codaf-muted">Your note: {call.decision_note}</span>
              )}
              {pending && (
                <div className="codaf-input-row">
                  <input
                    aria-label="Note for the agent"
                    placeholder="Optional note for the agent if you reject"
                    value={notes[call.request_id] ?? ""}
                    onChange={(e) =>
                      setNotes((prev) => ({ ...prev, [call.request_id]: e.target.value }))
                    }
                  />
                  {call.approvable && (
                    <button
                      type="button"
                      className="btn-primary"
                      aria-label="Approve"
                      onClick={() => onApprove?.(item, call)}
                    >
                      <CheckIcon size={14} />
                      <span>Approve{stepUp}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    aria-label="Reject"
                    onClick={() => onReject?.(item, call, (notes[call.request_id] ?? "").trim())}
                  >
                    <CloseIcon size={14} />
                    <span>Reject</span>
                  </button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </>
  );
}

/** A main-agent `dispatch_run` proposal (#184): approve every ticket at its hash, or dismiss. */
function ProposedRunCard({
  item,
  workspaceHost,
  stepUp,
  onApprove,
  onDismiss,
}: {
  item: AttentionItem;
  workspaceHost: string;
  stepUp: string;
  onApprove?: (item: AttentionItem) => void;
  onDismiss?: (item: AttentionItem) => void;
}) {
  const tickets = item.tickets ?? [];
  const unknown = item.unknown_issues ?? [];
  const links = tickets.filter((t) => t.issue_url && isAllowedOpenUrl(t.issue_url, workspaceHost));
  return (
    <>
      <div role="alert" className="codaf-untrusted-head" data-testid="untrusted-agent-banner">
        <AlertIcon size={15} />
        <span>
          <strong>Untrusted Agent Proposal</strong> — the main agent asks to launch these
          tickets; plain text only (no formatting or links)
        </span>
        {item.factory_id && <span className="codaf-pill">{item.factory_id}</span>}
      </div>
      <ul className="codaf-proposal-list">
        {tickets.map((t) => (
          // Ticket titles are agent-drafted: React text nodes only, never markup or a link
          <li key={t.issue_number} className="codaf-proposal-ticket" data-testid="proposal-ticket">
            <span className="codaf-proposal-head">
              <span className="codaf-tabular">#{t.issue_number}</span>
              <span className="codaf-proposal-title">{t.title}</span>
            </span>
            <span className="codaf-meta-strip">
              <span className={t.approved ? "codaf-pill is-ok" : "codaf-pill is-drafted"}>
                {t.approved ? "Approved" : "Needs approval"}
              </span>
              <span className="codaf-pill codaf-tabular">Est. ${t.est_usd.toFixed(2)}</span>
              <span className="codaf-pill codaf-mono" title={t.body_hash}>
                hash {t.body_hash.slice(0, 10)}
              </span>
              {t.paths.map((p) => (
                <code key={p}>{p}</code>
              ))}
              {t.depends_on.length > 0 && (
                <span className="codaf-muted">
                  Depends on {t.depends_on.map((d) => `#${d}`).join(", ")}
                </span>
              )}
            </span>
          </li>
        ))}
      </ul>
      {unknown.length > 0 && (
        <span className="codaf-muted">
          Not found: {unknown.map((n) => `#${n}`).join(", ")}. This proposal can only be dismissed.
        </span>
      )}
      {links.length > 0 && (
        <div className="codaf-meta-strip">
          {links.map((t) => (
            <a
              key={t.issue_number}
              className="codaf-md-link"
              href={t.issue_url!}
              target="_blank"
              rel="noopener noreferrer"
            >
              View issue #{t.issue_number} on GitHub ↗
            </a>
          ))}
        </div>
      )}
      <div className="codaf-item-row">
        <span className="codaf-muted">
          Approving approves each ticket at the hash shown. Every run still waits for the 6-check
          Gate.
        </span>
        <div className="codaf-input-row">
          <button
            type="button"
            className="btn-primary"
            disabled={tickets.length === 0 || unknown.length > 0}
            onClick={() => onApprove?.(item)}
          >
            <CheckIcon size={14} />
            <span>Approve &amp; Launch{stepUp}</span>
          </button>
          <button type="button" onClick={() => onDismiss?.(item)}>
            <CloseIcon size={14} />
            <span>Dismiss</span>
          </button>
        </div>
      </div>
    </>
  );
}

interface Props {
  items: AttentionItem[];
  workspaceHost?: string;
  loading?: boolean;
  onApproveTicket?: (item: AttentionItem) => void;
  onReplyInput?: (item: AttentionItem, answer: string) => void;
  onApproveMcp?: (item: AttentionItem) => void;
  onRejectMcp?: (item: AttentionItem) => void;
  onApproveProposal?: (item: AttentionItem) => void;
  onDismissProposal?: (item: AttentionItem) => void;
  onApproveCommand?: (item: AttentionItem, call: BlockedCall) => void;
  onRejectCommand?: (item: AttentionItem, call: BlockedCall, note: string) => void;
  onRetryRun?: (runId: string) => void;
  onOpenSetup?: () => void;
  onInspectRun?: (runId: string) => void;
  /** True only when a real passkey step-up will run (webauthnActive && !devMode) */
  showTouchIdBadge?: boolean;
}

export function AttentionQueue({
  items,
  workspaceHost = "localhost",
  loading = false,
  onApproveTicket,
  onReplyInput,
  onApproveMcp,
  onRejectMcp,
  onApproveProposal,
  onDismissProposal,
  onApproveCommand,
  onRejectCommand,
  onRetryRun,
  onOpenSetup,
  onInspectRun,
  showTouchIdBadge = false,
}: Props) {
  const stepUp = showTouchIdBadge ? " (Touch ID)" : "";
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [filter, setFilter] = useState<FilterKey>("all");

  const counts = useMemo(() => {
    const tally: Record<FilterKey, number> = {
      all: items.length,
      questions: 0,
      tickets: 0,
      mcp: 0,
      judge: 0,
      runs: 0,
    };
    for (const item of items) tally[bucketOf(item.kind)] += 1;
    return tally;
  }, [items]);

  const visibleItems = useMemo(
    () => (filter === "all" ? items : items.filter((i) => bucketOf(i.kind) === filter)),
    [items, filter]
  );

  return (
    <section className="codaf-section" aria-label="Attention Queue">
      <div className="codaf-section-head">
        <h2>Attention Queue ({items.length})</h2>
        <div className="codaf-filter-bar" role="tablist" aria-label="Filter Attention Queue">
          {(
            [
              ["all", "All"],
              ["questions", "Questions"],
              ["tickets", "Tickets"],
              ["mcp", "MCP Writes"],
              ["judge", "Judge"],
              ["runs", "Runs & Auth"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={filter === key}
              className={`codaf-filter-chip ${filter === key ? "is-active" : ""}`}
              onClick={() => setFilter(key)}
            >
              <span>{label}</span>
              <span className="codaf-tabular">{counts[key]}</span>
            </button>
          ))}
        </div>
      </div>

      {loading ? (
        <div className="codaf-skeleton-stack" aria-busy="true" aria-label="Loading attention queue">
          <div className="codaf-skeleton-row" />
          <div className="codaf-skeleton-row" />
        </div>
      ) : visibleItems.length === 0 ? (
        <div className="codaf-empty">
          <strong>All clear</strong>
          <p>
            {items.length === 0
              ? "No runs, ticket approvals, or MCP write requests need your decision right now."
              : "No items match this filter. Switch back to All to inspect remaining items."}
          </p>
        </div>
      ) : (
        visibleItems.map((item) => (
          <article
            key={item.id}
            className={articleClass(item)}
            data-testid={`attention-${item.kind}`}
          >
            {item.kind === "awaiting_input" && (item.approvals ?? []).length > 0 && (
              <BlockedCallsCard
                item={item}
                stepUp={stepUp}
                onApprove={onApproveCommand}
                onReject={onRejectCommand}
              />
            )}

            {item.kind === "awaiting_input" && (item.approvals ?? []).length === 0 && (
              <>
                <div
                  role="alert"
                  className="codaf-untrusted-head"
                  data-testid="untrusted-agent-banner"
                >
                  <AlertIcon size={15} />
                  <span>
                    <strong>Untrusted Agent Question</strong> — plain text only (no formatting or
                    links)
                  </span>
                  {item.factory_id && <span className="codaf-pill">{item.factory_id}</span>}
                </div>
                <pre className="codaf-plain-pre" data-testid="agent-question-text">
                  {item.question ?? ""}
                </pre>
                <form
                  className="codaf-input-row"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const ans = (answers[item.id] ?? "").trim();
                    if (!ans) return;
                    onReplyInput?.(item, ans);
                    setAnswers((prev) => ({ ...prev, [item.id]: "" }));
                  }}
                >
                  <input
                    aria-label={`Answer for ${item.run_id ?? item.id}`}
                    placeholder="Type a direct plain-text answer to unblock this run..."
                    value={answers[item.id] ?? ""}
                    onChange={(e) =>
                      setAnswers((prev) => ({ ...prev, [item.id]: e.target.value }))
                    }
                  />
                  <button type="submit" className="btn-primary">
                    Send Answer{stepUp}
                  </button>
                </form>
              </>
            )}

            {item.kind === "ticket_approval" && (
              <>
                <div className="codaf-item-row">
                  <div className="codaf-item-title-group">
                    <span className="codaf-pill is-drafted">Ticket Approval</span>
                    <strong>
                      {item.factory_id} #{item.issue_number}: {item.title}
                    </strong>
                  </div>
                  <button
                    type="button"
                    className="btn-primary"
                    onClick={() => onApproveTicket?.(item)}
                  >
                    <CheckIcon size={14} />
                    <span>Approve &amp; Launch{stepUp}</span>
                  </button>
                </div>
                <div className="codaf-meta-strip">
                  {item.issue_url && isAllowedOpenUrl(item.issue_url, workspaceHost) && (
                    <a
                      className="codaf-md-link"
                      data-testid="ticket-issue-link"
                      href={item.issue_url}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      View issue #{item.issue_number} on GitHub ↗
                    </a>
                  )}
                  {item.est_usd !== undefined && (
                    <span className="codaf-pill codaf-tabular">
                      Est. ${item.est_usd.toFixed(2)}
                    </span>
                  )}
                  {item.body_hash && (
                    <span className="codaf-pill codaf-mono" title={item.body_hash}>
                      hash {item.body_hash.slice(0, 10)}
                    </span>
                  )}
                  {(item.paths ?? []).map((p) => (
                    <code key={p}>{p}</code>
                  ))}
                  {(item.depends_on ?? []).length > 0 && (
                    <span className="codaf-muted">
                      Depends on {(item.depends_on ?? []).map((d) => `#${d}`).join(", ")}
                    </span>
                  )}
                </div>
              </>
            )}

            {item.kind === "proposed_run" && (
              <ProposedRunCard
                item={item}
                workspaceHost={workspaceHost}
                stepUp={stepUp}
                onApprove={onApproveProposal}
                onDismiss={onDismissProposal}
              />
            )}

            {item.kind === "mcp_write_approval" && (
              <>
                <div className="codaf-item-row">
                  <div className="codaf-item-title-group">
                    <span className="codaf-pill is-warn">
                      <ShieldIcon size={13} />
                      <span>MCP Write Approval</span>
                    </span>
                    <strong>{item.tool_name ?? "MCP tool"}</strong>
                    {item.factory_id && <span className="codaf-pill">{item.factory_id}</span>}
                  </div>
                  <div className="codaf-input-row">
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={!item.mcp_service}
                      onClick={() => onApproveMcp?.(item)}
                    >
                      Approve &amp; Execute{stepUp}
                    </button>
                    <button type="button" onClick={() => onRejectMcp?.(item)}>
                      <CloseIcon size={14} />
                      <span>Reject</span>
                    </button>
                  </div>
                </div>
                <div className="codaf-meta-strip">
                  {item.mcp_service ? (
                    <span className="codaf-pill codaf-mono" data-testid="mcp-service">
                      Runs on {item.mcp_service}
                    </span>
                  ) : (
                    <span className="codaf-pill is-warn" data-testid="mcp-service">
                      No MCP service recorded: reject it and ask again
                    </span>
                  )}
                  {item.args_sha256 && (
                    <span className="codaf-pill codaf-mono" title={item.args_sha256}>
                      sha256 {item.args_sha256.slice(0, 14)}…
                    </span>
                  )}
                </div>
                {item.args_json && (
                  <details className="codaf-details">
                    <summary>Inspect tool arguments</summary>
                    <pre className="codaf-plain-pre">
                      {JSON.stringify(item.args_json, null, 2)}
                    </pre>
                  </details>
                )}
              </>
            )}

            {(item.kind === "needs_human" ||
              item.kind === "in_review" ||
              item.kind === "paused_auth" ||
              item.kind === "failed") && (
              <>
                <div className="codaf-item-row">
                  <div className="codaf-item-title-group">
                    <span
                      className={
                        item.kind === "in_review" ? "codaf-pill is-landed" : "codaf-pill is-stopped"
                      }
                    >
                      {item.kind.replace("_", " ")}
                    </span>
                    <strong>
                      {item.factory_id} #{item.issue_number} ({item.run_id ?? item.id})
                    </strong>
                    {item.kind === "failed" && typeof item.attempt === "number" && (
                      <span className="codaf-pill codaf-tabular">attempt {item.attempt}</span>
                    )}
                  </div>
                  <div className="codaf-input-row">
                    {item.pr_url && isAllowedOpenUrl(item.pr_url, workspaceHost) && (
                      <a
                        className="codaf-btn-link"
                        href={item.pr_url}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        Open Pull Request
                      </a>
                    )}
                    {item.run_id && (
                      <button type="button" onClick={() => onInspectRun?.(item.run_id!)}>
                        Inspect Stream
                      </button>
                    )}
                    {(item.kind === "needs_human" || item.kind === "failed") && item.run_id && (
                      <button
                        type="button"
                        className="btn-primary"
                        onClick={() => onRetryRun?.(item.run_id!)}
                      >
                        Retry Run{stepUp}
                      </button>
                    )}
                  </div>
                </div>
                {item.kind === "failed" ? (
                  <p className="codaf-item-summary">{failedSummary(item)}</p>
                ) : (
                  item.summary && <p className="codaf-item-summary">{item.summary}</p>
                )}
              </>
            )}

            {item.kind === "injection" && <InjectionCard item={item} onInspectRun={onInspectRun} />}

            {item.kind === "stale_heartbeat" && (
              <>
                <div className="codaf-item-row">
                  <div className="codaf-item-title-group">
                    <span className="codaf-pill is-warn">
                      <AlertIcon size={13} />
                      <span>Worker offline</span>
                    </span>
                    <strong>{heartbeatSummary(item)}</strong>
                  </div>
                  <button type="button" className="btn-primary" onClick={() => onOpenSetup?.()}>
                    Open Settings
                  </button>
                </div>
                <div className="codaf-meta-strip">
                  {item.worker_id && (
                    <span className="codaf-pill codaf-mono" title="Worker id">
                      {item.worker_id}
                    </span>
                  )}
                  {typeof item.fencing_epoch === "number" && (
                    <span className="codaf-pill codaf-tabular">epoch {item.fencing_epoch}</span>
                  )}
                  {item.last_seen && (
                    <span className="codaf-muted">
                      Last heartbeat {formatLastSeen(item.last_seen)}
                    </span>
                  )}
                </div>
              </>
            )}

            {item.kind === "getting_started" && (
              <>
                <div className="codaf-item-row">
                  <div className="codaf-item-title-group">
                    <span className="codaf-pill is-accent">Get started</span>
                    <strong>Welcome to PartyFact</strong>
                  </div>
                </div>
                {item.summary && <p className="codaf-item-summary">{item.summary}</p>}
                <ol className="codaf-start-steps">
                  <li className="codaf-start-step">
                    <a className="codaf-btn-link btn-primary" href="#workspace">
                      Ask Genie
                    </a>
                    <span className="codaf-muted">
                      Question your Databricks data, or plan a coding task, in Chat.
                    </span>
                  </li>
                  <li className="codaf-start-step">
                    <a className="codaf-btn-link" href="#factories">
                      Register a factory
                    </a>
                    <span className="codaf-muted">
                      Point PartyFact at a GitHub repo and an intent so it can ship PRs.
                    </span>
                  </li>
                  {!item.github_signed_in && (
                    <li className="codaf-start-step">
                      <a className="codaf-btn-link" href="#settings">
                        Connect GitHub
                      </a>
                      <span className="codaf-muted">
                        Sign in so factories can sync issues and open pull requests.
                      </span>
                    </li>
                  )}
                </ol>
              </>
            )}

            {item.kind === "auth_warning" && (
              <div className="codaf-item-row">
                <div className="codaf-item-title-group">
                  <span className="codaf-pill is-warn">
                    <AlertIcon size={13} />
                    <span>Auth Attention</span>
                  </span>
                  <span>
                    Databricks session state is <code>{item.auth_state ?? "UNAUTHENTICATED"}</code>
                    . Renew Device-Code sign-in to keep unattended Sandboxes running.
                  </span>
                </div>
                <button type="button" className="btn-primary" onClick={() => onOpenSetup?.()}>
                  Open Setup &amp; Auth
                </button>
              </div>
            )}

            {!KNOWN_KINDS.has(item.kind) && (
              <div className="codaf-item-row">
                <div className="codaf-item-title-group">
                  <span className="codaf-pill">{item.kind.replace(/_/g, " ") || "attention"}</span>
                  <span>{item.summary || item.title || item.id}</span>
                </div>
              </div>
            )}
          </article>
        ))
      )}
    </section>
  );
}
