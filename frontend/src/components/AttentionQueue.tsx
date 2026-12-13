import { useState } from "react";

export interface AttentionItem {
  kind: "needs_human" | "awaiting_input" | "ticket_approval" | "mcp_write_approval" | "auth_warning";
  id: string;
  run_id?: string;
  factory_id?: string;
  issue_number?: number;
  title?: string;
  question?: string;
  summary?: string;
  args_sha256?: string;
}

interface Props {
  items: AttentionItem[];
  onApproveTicket?: (item: AttentionItem) => void;
  onReplyInput?: (item: AttentionItem, answer: string) => void;
}

export function AttentionQueue({ items, onApproveTicket, onReplyInput }: Props) {
  const [answers, setAnswers] = useState<Record<string, string>>({});

  return (
    <section aria-label="Attention Queue">
      <h2>Attention Queue ({items.length})</h2>
      {items.length === 0 && <p>All clear — no items awaiting your attention.</p>}
      {items.map((item) => (
        <article key={item.id} data-testid={`attention-${item.kind}`}>
          {item.kind === "awaiting_input" ? (
            <div>
              <div role="alert" data-testid="untrusted-agent-banner">
                <strong>Untrusted Agent Question</strong> — plain text only (no formatting or links)
              </div>
              {/* Strictly plain text node: React escapes all HTML/Markdown inertly */}
              <pre data-testid="agent-question-text">{item.question ?? ""}</pre>
              <div>
                <input
                  aria-label={`Answer for ${item.id}`}
                  value={answers[item.id] ?? ""}
                  onChange={(e) => setAnswers({ ...answers, [item.id]: e.target.value })}
                />
                <button
                  type="button"
                  onClick={() => onReplyInput?.(item, answers[item.id] ?? "")}
                >
                  Send Answer (WebAuthn)
                </button>
              </div>
            </div>
          ) : item.kind === "ticket_approval" ? (
            <div>
              <strong>Ticket Approval:</strong> {item.title}{" "}
              <button type="button" onClick={() => onApproveTicket?.(item)}>
                Approve Ticket (WebAuthn)
              </button>
            </div>
          ) : (
            <div>
              <strong>{item.kind}:</strong> {item.summary ?? item.title ?? item.id}
            </div>
          )}
        </article>
      ))}
    </section>
  );
}
