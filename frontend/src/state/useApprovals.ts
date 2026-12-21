import { useCallback, useMemo, useRef, useState } from "react";
import { ApiError, type ApprovalView } from "../api/views";
import { decide, type Decision, type DecisionAction, type ReceiptVerb } from "./approvalDecisions";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * Every decision waiting for the owner (`GET /api/approvals`, `ApprovalView[]`), polled with the
 * pinned tab, and the owner's decisions on them (#212). Decisions are native REST calls, never
 * A2UI actions (D6), bound to the view the card rendered (`approvalDecisions.ts`).
 *
 * A decision this tab made leaves a receipt at once, and keeps that approval out of `pending`
 * while a read still lists it (a read already on its way): the Floor and the agent panel, which
 * share this state, never offer the same decision twice. Only the same one: a flag's id is
 * `flag:<run_id>`, so newer flags on the run come back under the same id with a later
 * `created_at`, and they wait again. The view also lists the owner's own decisions of
 * the last 24 h (#220), from any tab, so receipts survive a reload (`decided`); an older one is
 * looked up by id when a turn names it (`lookUp`, `GET /api/approvals/{id}`).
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
  /** The view's decided items (the owner's, last 24 h, any tab) not made in this tab, newest first. */
  decided: Receipt[];
  /** The receipt for an approval: this tab's, the view's, or one looked up; null if none is known. */
  receiptFor(approvalId: string): Receipt | null;
  /** Look a decision up by id (once per id), for an approval the list no longer carries. */
  lookUp(approvalId: string): void;
  /** Send one decision, record its receipt, then refresh every view. Never rejects. */
  decide(action: DecisionAction): Promise<Decision>;
}

const VIEW_VERB: Partial<Record<ApprovalView["status"], ReceiptVerb>> = {
  denied: "denied",
  answered: "answered",
  dismissed: "dismissed",
};

/** What a decision was about, in one line (agent-written: the command, the runs, the tool). */
function subjectOf(a: ApprovalView): string {
  switch (a.kind) {
    case "command":
      return a.command?.command ?? "";
    case "run_proposal":
      return (a.proposal?.runs ?? []).map((r) => r.title ?? r.intent).join(", ");
    case "tool_write":
      return a.tool_write?.tool_name ?? "";
    case "question":
      return a.question?.text ?? "";
    case "flagged_content":
      return a.flag?.source ?? "";
  }
}

/**
 * A decided view as a receipt, in the Floor's own words for its status (the view's `receipt`
 * says the same verb). The owner's answer and deny note are never in the view, so an answered
 * question names the question. Null while pending, or for a status with no receipt.
 */
export function receiptOfView(a: ApprovalView): Receipt | null {
  if (a.status === "pending" || !a.decided_at) return null;
  const verb = a.status === "approved" ? (a.kind === "run_proposal" ? "approved" : "allowed") : VIEW_VERB[a.status];
  const at = Date.parse(a.decided_at);
  if (!verb || Number.isNaN(at)) return null;
  return { key: a.approval_id, verb, at, seq: a.seq, subject: subjectOf(a), agentWritten: true, createdAt: a.created_at, launched: [] };
}

function receiptOf(action: DecisionAction, verb: ReceiptVerb, at: number, launched: string[]): Receipt {
  if (action.type === "retry") {
    const run = action.run;
    const subject = run.title ?? run.intent;
    return { key: `stopped:${run.run_id}`, verb, at, seq: run.seq, subject, agentWritten: true, createdAt: run.ended_at ?? run.created_at, launched };
  }
  const a = action.approval;
  // The owner's own answer is what they decided; everything else names what the agent asked for
  const subject = action.type === "answer" ? action.text.trim() : a.kind === "question" ? "" : subjectOf(a);
  return { key: a.approval_id, verb, at, seq: a.seq, subject, agentWritten: action.type !== "answer", createdAt: a.created_at, launched };
}

export function useApprovals(session: Session): ApprovalsState {
  const { api, live, csrfToken, refreshAll } = session;
  const state = useView(useCallback(() => api.views.listApprovals(), [api]), { poll: true });
  const [receipts, setReceipts] = useState<Receipt[]>([]);
  // Looked up by id: a receipt, or null (still pending, not the owner's, gone, or unreadable)
  const [looked, setLooked] = useState<ReadonlyMap<string, Receipt | null>>(() => new Map());
  const asked = useRef(new Set<string>());

  const decided = useMemo(() => {
    const mine = new Set(receipts.map((r) => r.key));
    return (state.view ?? [])
      .flatMap((a) => {
        const r = mine.has(a.approval_id) ? null : receiptOfView(a);
        return r ? [r] : [];
      })
      .sort((a, b) => b.at - a.at);
  }, [state.view, receipts]);

  const receiptFor = useCallback(
    (id: string) =>
      receipts.find((r) => r.key === id) ?? decided.find((r) => r.key === id) ?? looked.get(id) ?? null,
    [receipts, decided, looked]
  );

  const lookUp = useCallback(
    (id: string) => {
      if (asked.current.has(id)) return;
      asked.current.add(id);
      void api.views.getApproval(id).then(
        (a) => setLooked((prev) => new Map(prev).set(id, receiptOfView(a))),
        (err: unknown) => {
          // The server said no (404: not the owner's, or gone): nothing to show. A transport
          // error or a 5xx is asked again on a later render
          if (err instanceof ApiError && !err.transient) setLooked((prev) => new Map(prev).set(id, null));
          else asked.current.delete(id);
        }
      );
    },
    [api]
  );

  const pending = useMemo(() => {
    const decided = new Map(receipts.map((r) => [r.key, r.createdAt]));
    return (state.view ?? [])
      .filter((a) => a.status === "pending" && decided.get(a.approval_id) !== a.created_at)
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

  return { ...state, pending, receipts, decided, receiptFor, lookUp, decide: decideAction };
}
