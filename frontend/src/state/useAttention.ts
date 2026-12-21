import { useCallback, useMemo, useState } from "react";
import type { AttentionItem, BlockedCall } from "../api/types";
import { countUrgentAttention } from "../hooks/useAttentionTitle";
import { failOn5xx, type LiveSlice, type Session } from "./useSession";
import {
  approvedTicketNotice,
  plural,
  queuedRunNotice,
  workerHold,
  type WorkerTruth,
} from "./workerTruth";

/**
 * Everything waiting for the owner and the native decisions on it (#201): ticket and proposal
 * approvals, run questions and blocked calls, MCP writes. Decisions are REST calls through
 * `src/api/`, never A2UI actions (invariant 8, Floorplan D6).
 */
export interface AttentionState {
  items: AttentionItem[];
  /** The badge, tab title and notification count (`countUrgentAttention`). */
  urgentCount: number;
  approveTicket(item: AttentionItem): Promise<void>;
  /** Answer an `awaiting_input` question. */
  answer(item: AttentionItem, answer: string): Promise<void>;
  approveMcpWrite(item: AttentionItem): Promise<void>;
  rejectMcpWrite(item: AttentionItem): Promise<void>;
  approveProposal(item: AttentionItem): Promise<void>;
  dismissProposal(item: AttentionItem): Promise<void>;
  /** Allow a blocked call for the next attempt only; the browser re-hashes the shown text. */
  approveCommand(item: AttentionItem, call: BlockedCall): Promise<void>;
  rejectCommand(item: AttentionItem, call: BlockedCall, note: string): Promise<void>;
  slice: LiveSlice;
}

/** Lowercase hex sha256 of the UTF-8 text, or null where Web Crypto is unavailable. */
async function sha256Hex(text: string): Promise<string | null> {
  if (!globalThis.crypto?.subtle) return null;
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

export function useAttention(
  session: Session,
  {
    worker,
    onWorkerPaused,
    initial,
  }: {
    /** For the "queued, but the worker is paused" notices. */
    worker: WorkerTruth;
    /** `/api/attention` also reports the pause flag. */
    onWorkerPaused: (paused: boolean) => void;
    /** Fixture mode: the items to show, with nothing requested. */
    initial?: AttentionItem[];
  }
): AttentionState {
  const { api, live, csrfToken, notify, refreshAll } = session;
  const [items, setItems] = useState<AttentionItem[]>(initial ?? []);
  const urgentCount = useMemo(() => countUrgentAttention(items), [items]);
  const writable = live && Boolean(csrfToken);

  const slice = useMemo<LiveSlice>(() => {
    const apply = (data: { items: AttentionItem[]; workerPaused: boolean | null } | null) => () => {
      if (!data) return;
      setItems(data.items);
      if (data.workerPaused !== null) onWorkerPaused(data.workerPaused);
    };
    return {
      async load() {
        return apply((await api.attention.list()).data);
      },
      async poll() {
        const read = await api.attention.list();
        failOn5xx(read);
        return apply(read.data);
      },
    };
  }, [api, onWorkerPaused]);

  const approveTicket = useCallback(
    async (item: AttentionItem) => {
      if (!writable || !item.factory_id || item.issue_number === undefined) return;
      const reply = await api.attention.approveTicket(
        item.factory_id,
        item.issue_number,
        {
          body_hash: item.body_hash ?? "",
          paths: item.paths ?? null,
          depends_on: item.depends_on ?? null,
        },
        csrfToken
      );
      if (reply.ok) {
        const notice = approvedTicketNotice(item.issue_number, reply.data ?? {}, worker);
        notify(notice.text, notice.tone);
      } else if (reply.status === 409) {
        notify("Ticket changed since review — refresh and re-inspect before approving", "err");
      } else {
        notify(reply.error, "err");
      }
      // A 409 means GitHub moved under the reviewer: reload so the card shows the new hash/paths
      await refreshAll();
    },
    [writable, api, csrfToken, worker, notify, refreshAll]
  );

  const answer = useCallback(
    async (item: AttentionItem, text: string) => {
      if (!text.trim()) return;
      const runId = item.run_id ?? item.id;
      if (!writable) return;
      const reply = await api.runs.answer(runId, text, csrfToken);
      if (reply.ok) {
        notify(`Recorded answer for ${runId}`);
        await refreshAll();
      } else {
        notify(reply.error, "err");
      }
    },
    [writable, api, csrfToken, notify, refreshAll]
  );

  const approveMcpWrite = useCallback(
    async (item: AttentionItem) => {
      const approvalId = item.approval_id ?? item.id;
      // No service, no approval (#184): the backend never falls back to a default service
      if (!writable || !item.args_sha256 || !item.mcp_service) return;
      const reply = await api.attention.approveMcpWrite(
        approvalId,
        item.args_sha256,
        item.mcp_service,
        csrfToken
      );
      if (reply.ok) {
        notify(`Executed approved MCP tool ${item.tool_name ?? approvalId}`);
        await refreshAll();
      } else {
        notify(reply.error, "err");
      }
    },
    [writable, api, csrfToken, notify, refreshAll]
  );

  const rejectMcpWrite = useCallback(
    async (item: AttentionItem) => {
      const approvalId = item.approval_id ?? item.id;
      if (!writable) return;
      const reply = await api.attention.rejectMcpWrite(approvalId, csrfToken);
      if (reply.ok) {
        notify(`Rejected MCP write ${approvalId}`);
        await refreshAll();
      } else {
        notify(reply.error, "err");
      }
    },
    [writable, api, csrfToken, notify, refreshAll]
  );

  const approveProposal = useCallback(
    async (item: AttentionItem) => {
      if (!writable || item.intake_id === undefined) return;
      // Every ticket at the hash, paths and dependencies the owner just read (all or none)
      const reply = await api.attention.approveProposal(item.intake_id, item.tickets ?? [], csrfToken);
      if (reply.ok) {
        const runs = (reply.data?.tickets ?? []).filter((t) => t.run_id).length;
        const queued = `Approved proposal: ${runs} ${plural(runs, "run", "runs")} queued`;
        const notice = workerHold(worker)
          ? queuedRunNotice(queued, worker)
          : { text: `${queued} for the 6-check Gate`, tone: "ok" as const };
        notify(notice.text, notice.tone);
      } else if (reply.status === 409) {
        notify("Proposal or a ticket changed since review — refresh and re-inspect", "err");
      } else {
        notify(reply.error, "err");
      }
      await refreshAll();
    },
    [writable, api, csrfToken, worker, notify, refreshAll]
  );

  const dismissProposal = useCallback(
    async (item: AttentionItem) => {
      if (!writable || item.intake_id === undefined) return;
      const reply = await api.attention.dismissProposal(item.intake_id, csrfToken);
      if (reply.ok) {
        notify(`Dismissed the proposed run for ${item.factory_id}`);
        await refreshAll();
      } else {
        notify(reply.error, "err");
      }
    },
    [writable, api, csrfToken, notify, refreshAll]
  );

  // #191: the hash is recomputed here over the exact text the card displayed, and the server
  // checks it against its own hash of the stored text. A hash from anywhere else is never used.
  const approveCommand = useCallback(
    async (item: AttentionItem, call: BlockedCall) => {
      const runId = item.run_id ?? item.id;
      if (!writable) return;
      const shown = await sha256Hex(call.command);
      if (!shown || shown !== call.command_sha256) {
        notify("This command changed since it was shown: refresh and re-inspect", "err");
        return;
      }
      const reply = await api.runs.approveBlockedCall(runId, call.request_id, shown, csrfToken);
      if (reply.ok) notify(`Approved for the next attempt of ${runId} only`);
      else notify(reply.error, "err");
      await refreshAll();
    },
    [writable, api, csrfToken, notify, refreshAll]
  );

  const rejectCommand = useCallback(
    async (item: AttentionItem, call: BlockedCall, note: string) => {
      const runId = item.run_id ?? item.id;
      if (!writable) return;
      const reply = await api.runs.rejectBlockedCall(runId, call.request_id, note, csrfToken);
      if (reply.ok) notify(`Rejected the blocked call on ${runId}`);
      else notify(reply.error, "err");
      await refreshAll();
    },
    [writable, api, csrfToken, notify, refreshAll]
  );

  return {
    items,
    urgentCount,
    approveTicket,
    answer,
    approveMcpWrite,
    rejectMcpWrite,
    approveProposal,
    dismissProposal,
    approveCommand,
    rejectCommand,
    slice,
  };
}
