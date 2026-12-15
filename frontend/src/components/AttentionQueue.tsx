import { useMemo, useState } from "react";
import { isAllowedOpenUrl } from "../a2ui/A2UISurface";
import { AlertIcon, CheckIcon, CloseIcon, ShieldIcon } from "./Icons";

export interface AttentionItem {
  kind:
    | "needs_human"
    | "awaiting_input"
    | "in_review"
    | "paused_auth"
    | "ticket_approval"
    | "mcp_write_approval"
    | "auth_warning";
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
  auth_state?: string;
  pr_url?: string | null;
  /** Built server-side from the owner-registered factory repo, never from ticket text */
  issue_url?: string | null;
}

type FilterKey = "all" | "questions" | "tickets" | "mcp" | "runs";

interface Props {
  items: AttentionItem[];
  workspaceHost?: string;
  loading?: boolean;
  onApproveTicket?: (item: AttentionItem) => void;
  onReplyInput?: (item: AttentionItem, answer: string) => void;
  onApproveMcp?: (item: AttentionItem) => void;
  onRejectMcp?: (item: AttentionItem) => void;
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
  onRetryRun,
  onOpenSetup,
  onInspectRun,
  showTouchIdBadge = false,
}: Props) {
  const stepUp = showTouchIdBadge ? " (Touch ID)" : "";
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [filter, setFilter] = useState<FilterKey>("all");

  const counts = useMemo(
    () => ({
      all: items.length,
      questions: items.filter((i) => i.kind === "awaiting_input").length,
      tickets: items.filter((i) => i.kind === "ticket_approval").length,
      mcp: items.filter((i) => i.kind === "mcp_write_approval").length,
      runs: items.filter((i) =>
        ["needs_human", "in_review", "paused_auth", "auth_warning"].includes(i.kind)
      ).length,
    }),
    [items]
  );

  const visibleItems = useMemo(() => {
    if (filter === "all") return items;
    if (filter === "questions") return items.filter((i) => i.kind === "awaiting_input");
    if (filter === "tickets") return items.filter((i) => i.kind === "ticket_approval");
    if (filter === "mcp") return items.filter((i) => i.kind === "mcp_write_approval");
    return items.filter((i) =>
      ["needs_human", "in_review", "paused_auth", "auth_warning"].includes(i.kind)
    );
  }, [items, filter]);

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
            className={item.kind === "awaiting_input" ? "codaf-untrusted" : "codaf-item"}
            data-testid={`attention-${item.kind}`}
          >
            {item.kind === "awaiting_input" && (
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
                    <span className="codaf-pill is-accent">Ticket Approval</span>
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
                {item.args_sha256 && (
                  <div className="codaf-meta-strip">
                    <span className="codaf-pill codaf-mono" title={item.args_sha256}>
                      sha256 {item.args_sha256.slice(0, 14)}…
                    </span>
                  </div>
                )}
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
              item.kind === "paused_auth") && (
              <>
                <div className="codaf-item-row">
                  <div className="codaf-item-title-group">
                    <span
                      className={
                        item.kind === "in_review"
                          ? "codaf-pill is-ok"
                          : item.kind === "paused_auth"
                            ? "codaf-pill is-warn"
                            : "codaf-pill is-err"
                      }
                    >
                      {item.kind.replace("_", " ")}
                    </span>
                    <strong>
                      {item.factory_id} #{item.issue_number} ({item.run_id ?? item.id})
                    </strong>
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
                    {item.kind === "needs_human" && item.run_id && (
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
                {item.summary && <p className="codaf-item-summary">{item.summary}</p>}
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
          </article>
        ))
      )}
    </section>
  );
}
