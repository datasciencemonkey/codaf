import { useState } from "react";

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
  question?: string;
  summary?: string;
  body_hash?: string;
  paths?: string[];
  depends_on?: number[];
  approval_id?: string;
  tool_name?: string;
  args_json?: Record<string, unknown>;
  args_sha256?: string;
  pr_url?: string;
}

interface Props {
  items: AttentionItem[];
  onApproveTicket?: (item: AttentionItem) => void;
  onReplyInput?: (item: AttentionItem, answer: string) => void;
}

export function AttentionQueue({ items, onApproveTicket, onReplyInput }: Props) {
  const [answers, setAnswers] = useState<Record<string, string>>({});

  return (
    <section className="codaf-section" aria-label="Attention Queue">
      <div className="codaf-section-head">
        <h2>Attention Queue ({items.length})</h2>
      </div>
      {items.length === 0 && <p>All clear — no items awaiting your attention.</p>}
      {items.map((item) => (
        <article
          key={item.id}
          className={item.kind === "awaiting_input" ? "codaf-untrusted" : "codaf-item"}
          data-testid={`attention-${item.kind}`}
        >
          {item.kind === "awaiting_input" ? (
            <>
              <div role="alert" className="codaf-untrusted-head" data-testid="untrusted-agent-banner">
                <strong>Untrusted Agent Question</strong> — plain text only (no formatting or links)
              </div>
              {/* Strictly plain text node: React escapes all HTML/Markdown inertly */}
              <pre className="codaf-plain-pre" data-testid="agent-question-text">
                {item.question ?? ""}
              </pre>
              <div className="codaf-input-row">
                <input
                  aria-label={`Answer for ${item.id}`}
                  placeholder="Type your response to resume this run..."
                  value={answers[item.id] ?? ""}
                  onChange={(e) => setAnswers({ ...answers, [item.id]: e.target.value })}
                />
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => onReplyInput?.(item, answers[item.id] ?? "")}
                >
                  Send Answer (WebAuthn)
                </button>
              </div>
            </>
          ) : item.kind === "ticket_approval" ? (
            <div className="codaf-item-row">
              <div>
                <strong>Ticket Approval</strong>
                <div>{item.title}</div>
              </div>
              <button
                type="button"
                className="btn-primary"
                onClick={() => onApproveTicket?.(item)}
              >
                Approve Ticket (WebAuthn)
              </button>
            </div>
          ) : (
            <div className="codaf-item-row">
              <div>
                <strong>{item.kind}</strong>
                <div>{item.summary ?? item.title ?? item.id}</div>
              </div>
            </div>
          )}
        </article>
      ))}
    </section>
  );
}
