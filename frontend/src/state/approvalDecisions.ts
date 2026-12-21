import type { PartyFactApi } from "../api/client";
import type { Reply } from "../api/http";
import type { ApprovalView, RunView } from "../api/types";

/**
 * The owner's decisions on what needs them (Floorplan spec §2.8, #212): native REST writes
 * through the existing write modules, never A2UI actions (invariant 8, D6). Each one is bound to
 * exactly what the card showed, from the very `ApprovalView` the card rendered:
 *
 * - **command**: the browser's own sha256 of the command text on the card. It must equal the
 *   view's `command_sha256` (the app's hash of the stored text) or nothing is sent; the route
 *   checks it again (#191). Text outside printable ASCII, `\n` and `\t` cannot be shown exactly,
 *   so it is never sent for approval, whatever the view says.
 * - **run_proposal**: every run's `issue_number`, `body_hash`, `paths` and `depends_on` (#184);
 *   the route approves all of them or none.
 * - **tool_write**: `arguments_sha256` and `mcp_service` (#184); no service, no approval.
 * - **flagged_content**: dismissed with the `results_event_id` the card showed (#220); newer
 *   results answer 409, so flags the owner never saw are never dismissed.
 *
 * Ids follow the contract's scheme (`proposal:<intake_id>`, `command:<request_id>`,
 * `tool_write:<approval_id>`, `question:<run_id>`; project-knowhow/floorplan-contract-198.md).
 */

export type ReceiptVerb = "approved" | "allowed" | "denied" | "answered" | "retried" | "dismissed";

/** `launched`: the runs the write started (a proposal's tickets, a retry's new attempt). */
export type Decision = { ok: true; verb: ReceiptVerb; launched: string[] } | { ok: false; error: string };

export type DecisionAction =
  | { type: "approve"; approval: ApprovalView }
  | { type: "deny"; approval: ApprovalView; note?: string }
  | { type: "answer"; approval: ApprovalView; text: string }
  | { type: "dismiss"; approval: ApprovalView }
  | { type: "retry"; run: RunView };

const UNREACHABLE = "Couldn't reach PartyFact. Try again.";
const CHANGED = "This changed since you read it. Look again, then decide.";
const DECIDED = "This was already decided.";
const NEWER_FLAGS = "Newer flagged content arrived since you looked. Review it, then dismiss.";

/** What pf-guard and the app can show exactly (`approvals._SHOWABLE_RE`). */
const SHOWABLE = /^[\x20-\x7e\n\t]*$/;

export const isShowableCommand = (text: string) => SHOWABLE.test(text);

/** Lowercase hex sha256 of the UTF-8 text, or null where Web Crypto is unavailable. */
export async function sha256Hex(text: string): Promise<string | null> {
  if (!globalThis.crypto?.subtle) return null;
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** The id after `<prefix>:`, or null. */
function idAfter(approvalId: string, prefix: string): string | null {
  return approvalId.startsWith(`${prefix}:`) ? approvalId.slice(prefix.length + 1) || null : null;
}

function numericId(approvalId: string, prefix: string): number | null {
  const id = idAfter(approvalId, prefix);
  return id !== null && /^\d+$/.test(id) ? Number(id) : null;
}

/** What the decision would do, for "Couldn't … Try again." */
function phrase(action: DecisionAction): string {
  if (action.type === "retry") return "start the run again";
  if (action.type === "answer") return "send your answer";
  if (action.type === "dismiss") return "dismiss this";
  if (action.type === "deny") return "deny this";
  const kind = action.approval.kind;
  return kind === "run_proposal" ? "approve this run" : kind === "command" ? "allow this command" : "allow this change";
}

type Send = () => Promise<Reply<unknown>>;

/** The write for this decision, or a refusal in plain words when the card cannot bind it. */
async function plan(api: PartyFactApi, csrf: string, action: DecisionAction): Promise<Send | string> {
  if (action.type === "retry") return () => api.runs.retry(action.run.run_id, csrf);
  const a = action.approval;
  const cant = `Couldn't ${phrase(action)}. Try again.`;

  if (action.type === "answer") {
    const text = action.text.trim();
    if (a.kind !== "question" || !a.run_id || !text) return cant;
    return () => api.runs.answer(a.run_id!, text, csrf);
  }
  if (action.type === "dismiss") {
    // The results the card showed, never a newer read's
    const resultsEventId = a.flag?.results_event_id;
    if (a.kind !== "flagged_content" || !a.run_id || typeof resultsEventId !== "number") return cant;
    return () => api.runs.dismissFlags(a.run_id!, resultsEventId, csrf);
  }

  switch (a.kind) {
    case "command": {
      const requestId = numericId(a.approval_id, "command");
      if (requestId === null || !a.run_id || !a.command) return cant;
      const runId = a.run_id;
      if (action.type === "deny") {
        return () => api.runs.rejectBlockedCall(runId, requestId, (action.note ?? "").trim(), csrf);
      }
      if (!isShowableCommand(a.command.command)) {
        return "This command has characters that can't be shown exactly, so it can't be allowed.";
      }
      // The hash of the text the card displayed, never one taken from anywhere else
      const shown = await sha256Hex(a.command.command);
      if (shown === null) return "This browser can't check the command, so it can't be allowed here.";
      if (shown !== a.command.command_sha256) return CHANGED;
      return () => api.runs.approveBlockedCall(runId, requestId, shown, csrf);
    }
    case "run_proposal": {
      const intakeId = numericId(a.approval_id, "proposal");
      if (intakeId === null) return cant;
      if (action.type === "deny") return () => api.attention.dismissProposal(intakeId, csrf);
      const runs = a.proposal?.runs ?? [];
      if (runs.length === 0 || (a.proposal?.unknown_issues.length ?? 0) > 0) return cant;
      return () => api.attention.approveProposal(intakeId, runs, csrf);
    }
    case "tool_write": {
      const id = idAfter(a.approval_id, "tool_write");
      if (id === null || !a.tool_write) return cant;
      if (action.type === "deny") return () => api.attention.rejectMcpWrite(id, csrf);
      const { arguments_sha256: sha, mcp_service: service } = a.tool_write;
      if (!sha || !service) return cant;
      return () => api.attention.approveMcpWrite(id, sha, service, csrf);
    }
    default:
      return cant;
  }
}

function verbOf(action: DecisionAction): ReceiptVerb {
  if (action.type === "retry") return "retried";
  if (action.type === "answer") return "answered";
  if (action.type === "dismiss") return "dismissed";
  if (action.type === "deny") return "denied";
  return action.approval.kind === "run_proposal" ? "approved" : "allowed";
}

/** The runs a write's reply says it started: `{tickets: [{run_id}]}` or a retry's `{run_id}`. */
function launchedBy(action: DecisionAction, data: unknown): string[] {
  const body = (data ?? {}) as { run_id?: unknown; tickets?: { run_id?: unknown }[] };
  const ids =
    action.type === "retry"
      ? [body.run_id]
      : action.type === "approve" && action.approval.kind === "run_proposal"
        ? (Array.isArray(body.tickets) ? body.tickets : []).map((t) => t?.run_id)
        : [];
  return ids.filter((id): id is string => typeof id === "string" && id !== "");
}

/** Send one decision. Never rejects: a failure comes back as plain words for the card. */
export async function decide(api: PartyFactApi, csrf: string, action: DecisionAction): Promise<Decision> {
  if (!csrf) return { ok: false, error: UNREACHABLE };
  let reply: Reply<unknown>;
  try {
    const send = await plan(api, csrf, action);
    if (typeof send === "string") return { ok: false, error: send };
    reply = await send();
  } catch {
    return { ok: false, error: UNREACHABLE };
  }
  if (reply.ok) return { ok: true, verb: verbOf(action), launched: launchedBy(action, reply.data) };
  if (action.type === "dismiss" && reply.status === 409) {
    // `dismiss_judge_flags` answers 409 for both: these flags are dismissed already (another tab,
    // a lost reply), or newer ones arrived that the owner hasn't seen
    return /already dismissed/i.test(reply.error) ? { ok: true, verb: "dismissed", launched: [] } : { ok: false, error: NEWER_FLAGS };
  }
  if (reply.status === 409) return { ok: false, error: CHANGED };
  if (reply.status === 404) return { ok: false, error: DECIDED };
  return { ok: false, error: `Couldn't ${phrase(action)}. Try again.` };
}
