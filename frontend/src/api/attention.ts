import { enc, record, type Http, type Read, type Reply } from "./http";
import type { AttentionItem, AttentionList, ProposalLaunch, ProposalTicket, TicketLaunch } from "./types";

/**
 * Everything waiting for the owner, and the native decisions on it. Approvals are four route
 * families today (tickets, proposals, run approvals in `runs.ts`, MCP writes); the contract's
 * `ApprovalView` unifies them (spec §7.2).
 */
export interface AttentionApi {
  list(): Promise<Read<AttentionList>>;
  /** Approve & Launch one ticket at the hash, paths and dependencies the owner read. */
  approveTicket(
    factoryId: string,
    issueNumber: number,
    expected: { body_hash: string; paths: string[] | null; depends_on: number[] | null },
    csrf: string
  ): Promise<Reply<TicketLaunch>>;
  /** Every ticket of a main-agent proposal, all or none (#184), at what the owner read. */
  approveProposal(
    intakeId: number,
    tickets: readonly ProposalTicketBinding[],
    csrf: string
  ): Promise<Reply<ProposalLaunch>>;
  dismissProposal(intakeId: number, csrf: string): Promise<Reply<unknown>>;
  /** Run a held MCP write, bound to its args hash and service (#184). */
  approveMcpWrite(
    approvalId: string,
    argsSha256: string,
    mcpService: string,
    csrf: string
  ): Promise<Reply<unknown>>;
  rejectMcpWrite(approvalId: string, csrf: string): Promise<Reply<unknown>>;
}

/** What approving a proposal's ticket binds to: the legacy card's ticket or a `ProposedRun`. */
export type ProposalTicketBinding = Pick<ProposalTicket, "issue_number" | "body_hash" | "paths" | "depends_on">;

export function parseAttention(body: unknown): AttentionList {
  const b = record(body) ?? {};
  return {
    items: Array.isArray(b.items) ? (b.items as AttentionItem[]) : [],
    workerPaused: typeof b.worker_paused === "boolean" ? b.worker_paused : null,
  };
}

export function createAttentionApi(http: Http): AttentionApi {
  return {
    list: () => http.read("/api/attention", parseAttention),
    approveTicket: (factoryId, issueNumber, expected, csrf) =>
      http.write<TicketLaunch>("POST", `/api/tickets/${enc(factoryId)}/${issueNumber}/approve`, csrf, {
        expected_body_hash: expected.body_hash,
        expected_paths: expected.paths,
        expected_depends_on: expected.depends_on,
      }),
    approveProposal: (intakeId, tickets, csrf) =>
      http.write<ProposalLaunch>("POST", `/api/proposals/${intakeId}/approve`, csrf, {
        tickets: tickets.map((t) => ({
          issue_number: t.issue_number,
          expected_body_hash: t.body_hash,
          expected_paths: t.paths,
          expected_depends_on: t.depends_on,
        })),
      }),
    dismissProposal: (intakeId, csrf) => http.write("POST", `/api/proposals/${intakeId}/dismiss`, csrf),
    approveMcpWrite: (approvalId, argsSha256, mcpService, csrf) =>
      http.write("POST", `/api/mcp-approvals/${enc(approvalId)}/approve`, csrf, {
        expected_args_sha256: argsSha256,
        expected_mcp_service: mcpService,
      }),
    rejectMcpWrite: (approvalId, csrf) =>
      http.write("POST", `/api/mcp-approvals/${enc(approvalId)}/reject`, csrf),
  };
}
