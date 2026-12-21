import { useCallback, useMemo, useState } from "react";
import type { ApprovalView } from "../api/views";
import { decide, type Decision, type DecisionAction, type ReceiptVerb } from "./approvalDecisions";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * Every decision waiting for the owner (`GET /api/approvals`, `ApprovalView[]`), polled with the
 * pinned tab, and the owner's decisions on them (#212). Decisions are native REST calls, never
 * A2UI actions (D6), bound to the view the card rendered (`approvalDecisions.ts`).
 *
 * A decision this tab made leaves a receipt. `/api/approvals` lists pending items only, and
 * some stay listed after a decision (an answered question waits for the worker to resume the
 * run), so a receipt also keeps its approval out of `pending`: the Floor and the agent panel,
 * which share this state, never offer the same decision twice.
 */
export interface Receipt {
  /** The approval id, or `stopped:<run_id>` for a stopped run tried again. */
  key: string;
  verb: ReceiptVerb;
  /** When the server accepted it (epoch ms). */
  at: number;
  seq: number | null;
  /** What was decided, in one line: the command, the runs, the tool, the answer. */
  subject: string;
  /** The subject came from the agent (everything but the owner's own answer). */
  agentWritten: boolean;
  /** Keeps the receipt where its card was. */
  createdAt: string;
  /** The runs the decision started (their bays arrive from the card, §4.2 #2). */
  launched: string[];
}

export interface ApprovalsState extends ViewState<ApprovalView[]> {
  /** Still waiting (status "pending", not decided in this tab), oldest first. */
  pending: ApprovalView[];
  /** Decisions made in this tab, newest first. */
  receipts: Receipt[];
  /** Send one decision, record its receipt, then refresh every view. Never rejects. */
  decide(action: DecisionAction): Promise<Decision>;
}

function receiptOf(action: DecisionAction, verb: ReceiptVerb, at: number, launched: string[]): Receipt {
  if (action.type === "retry") {
    const run = action.run;
    const subject = run.title ?? run.intent;
    return { key: `stopped:${run.run_id}`, verb, at, seq: run.seq, subject, agentWritten: true, createdAt: run.ended_at ?? run.created_at, launched };
  }
  const a = action.approval;
  const subject =
    action.type === "answer"
      ? action.text.trim()
      : a.kind === "command"
        ? (a.command?.command ?? "")
        : a.kind === "run_proposal"
          ? (a.proposal?.runs ?? []).map((r) => r.title ?? r.intent).join(", ")
          : a.kind === "tool_write"
            ? (a.tool_write?.tool_name ?? "")
            : "";
  return { key: a.approval_id, verb, at, seq: a.seq, subject, agentWritten: action.type !== "answer", createdAt: a.created_at, launched };
}

export function useApprovals(session: Session): ApprovalsState {
  const { api, live, csrfToken, refreshAll } = session;
  const state = useView(useCallback(() => api.views.listApprovals(), [api]), { poll: true });
  const [receipts, setReceipts] = useState<Receipt[]>([]);

  const pending = useMemo(() => {
    const decided = new Set(receipts.map((r) => r.key));
    return (state.view ?? [])
      .filter((a) => a.status === "pending" && !decided.has(a.approval_id))
      .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
  }, [state.view, receipts]);

  const decideAction = useCallback(
    async (action: DecisionAction): Promise<Decision> => {
      const result = await decide(api, live ? csrfToken : "", action);
      if (result.ok) {
        const receipt = receiptOf(action, result.verb, Date.now(), result.launched);
        setReceipts((prev) => [receipt, ...prev.filter((r) => r.key !== receipt.key)]);
      }
      // Decided, changed under the owner or already gone: every view reads again
      await refreshAll();
      return result;
    },
    [api, live, csrfToken, refreshAll]
  );

  return { ...state, pending, receipts, decide: decideAction };
}
