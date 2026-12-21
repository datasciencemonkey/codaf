import { useEffect } from "react";
import type { Decision, DecisionAction } from "../state/approvalDecisions";
import type { ApprovalsState } from "../state/useApprovals";
import { ApprovalCard } from "./ApprovalCard";
import { clock, verbWord } from "./approvalText";

/**
 * A decision a turn raised (D6: a native card, never A2UI): its receipt once decided, here, in
 * another tab or before a reload ("Approved 14:02"); the card while it waits; else nothing. A
 * decision the approvals list no longer carries (over 24 h old) is looked up by id once the
 * list has been read.
 */
export function TurnApproval({
  id,
  approvals,
  allowedHosts,
  onDecide,
  onOpenRun,
}: {
  id: string;
  approvals: ApprovalsState;
  allowedHosts: readonly string[];
  onDecide: (action: DecisionAction) => Promise<Decision>;
  onOpenRun: (runId: string) => void;
}) {
  const receipt = approvals.receiptFor(id);
  const approval = receipt ? undefined : approvals.pending.find((a) => a.approval_id === id);
  const listed = approvals.view?.some((a) => a.approval_id === id) ?? false;
  const { lookUp } = approvals;
  const unknown = approvals.view !== null && !receipt && !approval && !listed;
  // Again on each read of the list, after a lookup that could not be read
  const read = approvals.view;
  useEffect(() => {
    if (unknown) lookUp(id);
  }, [unknown, lookUp, id, read]);
  if (receipt) {
    return (
      <p className="fp-turn-receipt">
        {verbWord(receipt.verb)} {clock(receipt.at)}
      </p>
    );
  }
  return approval ? (
    <ApprovalCard
      approval={approval}
      now={Date.now()}
      allowedHosts={allowedHosts}
      onDecide={onDecide}
      onOpenRun={onOpenRun}
      anchor={false}
    />
  ) : null;
}
