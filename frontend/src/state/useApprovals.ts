import { useCallback, useMemo } from "react";
import type { ApprovalView } from "../api/views";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * Every decision waiting for the owner (`GET /api/approvals`, `ApprovalView[]`), polled with the
 * pinned tab. Decisions are native REST calls, never A2UI actions (D6): until the contract adds
 * decision routes, they map onto the legacy writes through the ids the views carry
 * (`proposal:<intake_id>`, `command:<request_id>`, `tool_write:<approval_id>`,
 * `question:<run_id>`, `flag:<run_id>`; project-knowhow/floorplan-contract-198.md).
 */
export interface ApprovalsState extends ViewState<ApprovalView[]> {
  /** The ones still waiting (status "pending"), oldest first. */
  pending: ApprovalView[];
}

export function useApprovals(session: Session): ApprovalsState {
  const { api } = session;
  const state = useView(useCallback(() => api.views.listApprovals(), [api]), { poll: true });
  const pending = useMemo(
    () =>
      (state.view ?? [])
        .filter((a) => a.status === "pending")
        .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at)),
    [state.view]
  );
  return { ...state, pending };
}
