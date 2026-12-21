import { useId, useState } from "react";
import type { ApprovalView, ProposalTicket } from "../api/types";
import type { Session } from "../state/useSession";

/**
 * A decision an agent turn raised, under that turn in the agent panel (Floorplan spec §2.8).
 *
 * Security invariant 8 (D6): Approve and Deny are native buttons calling the REST routes through
 * `src/api` (`api.attention.approveProposal` / `dismissProposal`, bound to the tickets' body
 * hashes, paths and dependencies the owner read). They are never A2UI actions: the turn carries
 * only `approval_ids`, and this card looks each one up in `GET /api/approvals`.
 *
 * A run proposal is decided right here. Every other kind (a command to allow, a question, a tool
 * write, flagged content) is decided in Needs you, where S4's `ApprovalCard` and its hold to
 * allow live; this card names it and goes there. S4's card replaces this one in both places.
 * All agent-written text is a text node, tagged "Agent-written".
 */
export interface PanelApprovalProps {
  approvalId: string;
  /** From `GET /api/approvals`; undefined once it is no longer listed. */
  approval: ApprovalView | undefined;
  session: Session;
  /** The decision landed: re-read the Floor and the conversation. */
  onDecided(): void;
  /** Go to the card in Needs you. */
  onReview(): void;
}

const TITLES: Record<ApprovalView["kind"], string> = {
  run_proposal: "Approve this run?",
  command: "Allow this command?",
  tool_write: "Allow this change?",
  question: "The agent asks:",
  flagged_content: "Review flagged content",
};

const AGENTS: Record<string, string> = { claude: "Claude Code", codex: "Codex" };

const RECEIPT_WORD: Partial<Record<ApprovalView["status"], string>> = {
  approved: "Approved",
  denied: "Denied",
  answered: "Answered",
  dismissed: "Dismissed",
  expired: "Expired",
};

const clock = (iso: string | number) =>
  new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });

function Receipt({ text }: { text: string }) {
  return <p className="fp-approval-receipt">{text}</p>;
}

export function PanelApproval({ approvalId, approval, session, onDecided, onReview }: PanelApprovalProps) {
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  const [decided, setDecided] = useState<{ word: string; at: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (decided) return <Receipt text={`${decided.word} ${clock(decided.at)}`} />;
  // Decided elsewhere (Needs you, another tab), or no longer known: nothing to decide here
  if (!approval) return null;
  if (approval.status !== "pending") {
    const word = RECEIPT_WORD[approval.status] ?? "Decided";
    return <Receipt text={approval.receipt ?? (approval.decided_at ? `${word} ${clock(approval.decided_at)}` : word)} />;
  }

  const intakeId = /^proposal:(\d+)$/.exec(approvalId)?.[1];
  // Decided here only with the id its route takes; anything else goes to Needs you
  const proposal = approval.kind === "run_proposal" && intakeId ? approval.proposal : null;

  const decide = async (approve: boolean) => {
    if (!intakeId || !proposal || busy) return;
    setBusy(true);
    setError(null);
    const { api, csrfToken } = session;
    const tickets: ProposalTicket[] = proposal.runs.map((r) => ({
      issue_number: r.issue_number,
      title: r.title ?? r.intent,
      body_hash: r.body_hash,
      paths: r.paths,
      depends_on: r.depends_on,
      est_usd: r.est_usd,
      approved: false,
      issue_url: r.issue_url,
    }));
    try {
      const reply = approve
        ? await api.attention.approveProposal(Number(intakeId), tickets, csrfToken)
        : await api.attention.dismissProposal(Number(intakeId), csrfToken);
      if (reply.ok) setDecided({ word: approve ? "Approved" : "Denied", at: Date.now() });
      else setError(reply.error);
    } catch {
      setError("Couldn't reach PartyFact. Try again.");
    } finally {
      setBusy(false);
      onDecided();
    }
  };

  const canApprove = approval.actions.includes("approve");
  const canDeny = approval.actions.includes("deny");
  return (
    <section className="fp-approval" role="group" aria-labelledby={titleId} data-kind={approval.kind}>
      <h3 className="fp-approval-title" id={titleId}>
        {TITLES[approval.kind]}
      </h3>
      {proposal ? (
        <ul className="fp-approval-runs">
          {proposal.runs.map((r) => (
            <li key={r.issue_number} className="fp-approval-run">
              <span className="fp-data">{r.repo}</span>
              <span>{r.intent}</span>
              <span className="fp-muted">{AGENTS[r.agent] ?? r.agent}</span>
            </li>
          ))}
        </ul>
      ) : (
        approval.repo && <p className="fp-data fp-approval-where">{approval.repo}</p>
      )}
      {/* What each run checks, and the why, came from the agent: one tag says so */}
      {approval.agent_text ? (
        <p className="fp-approval-why">
          “{approval.agent_text}”<span className="fp-agent-text">Agent-written</span>
        </p>
      ) : (
        proposal && <p className="fp-approval-why fp-agent-text">Agent-written</p>
      )}
      {proposal && proposal.unknown_issues.length > 0 && (
        <p className="fp-muted">Some proposed tickets no longer exist, so this can only be denied.</p>
      )}
      {error && (
        <p className="fp-approval-error" role="alert">
          {error}
        </p>
      )}
      <div className="fp-approval-actions">
        {proposal ? (
          <>
            {canDeny && (
              <button type="button" className="fp-approval-deny" disabled={busy} onClick={() => void decide(false)}>
                Deny
              </button>
            )}
            {canApprove && (
              <button type="button" className="fp-approval-approve" disabled={busy} onClick={() => void decide(true)}>
                Approve run
              </button>
            )}
          </>
        ) : (
          <button type="button" className="fp-approval-deny" onClick={onReview}>
            Review in Needs you
          </button>
        )}
      </div>
    </section>
  );
}
