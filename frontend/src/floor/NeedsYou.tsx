import { useCallback, useEffect, useRef, useState } from "react";
import type { RunView } from "../api/types";
import type { DecisionAction } from "../state/approvalDecisions";
import type { ApprovalsState, Receipt } from "../state/useApprovals";
import { AgentText, ApprovalCard, StoppedRunCard } from "./ApprovalCard";
import { KNOWN_KINDS, cardAnchorId, clock, verbWord } from "./approvalText";
import { bayNumber } from "./floorModel";
import { Section } from "./Section";
import "./needsYou.styles.css";

/**
 * Needs you (Floorplan spec §2.3, §2.8, #212): the owner's turn. The decisions come first, oldest
 * first; then runs that stopped and can be tried again; then flagged content to review and
 * dismiss. A card the owner decides collapses in place to a one-line receipt ("Allowed 14:02
 * · git push --force origin main"), focus moves onto it, and a live region says it.
 *
 * Hidden when there is nothing to show. A receipt stays for ten minutes after the decision, and
 * longer while the server still lists the approval as pending. The view carries the owner's
 * decisions (#220), so a receipt survives a reload, and a card decided in another tab collapses
 * into its receipt on the next read.
 */

const RECEIPT_MS = 10 * 60_000;
/** A card first seen after the first read just arrived: it pings once (§4.2 #8). */
const FRESH_MS = 2_000;

export interface NeedsYouProps {
  approvals: ApprovalsState;
  /** Runs whose `needs_you.reason` is "stopped". */
  stoppedRuns: readonly RunView[];
  now: number;
  allowedHosts: readonly string[];
  onOpenRun: (runId: string) => void;
}

type Entry =
  | { key: string; group: number; at: string; card: "approval"; approval: ApprovalsState["pending"][number] }
  | { key: string; group: number; at: string; card: "stopped"; run: RunView }
  | { key: string; group: number; at: string; card: "receipt"; receipt: Receipt };

function ReceiptRow({ receipt, focus }: { receipt: Receipt; focus: boolean }) {
  const ref = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (focus) ref.current?.focus({ preventScroll: true });
  }, [focus]);
  const denied = receipt.verb === "denied";
  return (
    <li
      ref={ref}
      className="fp-receipt"
      id={cardAnchorId(receipt.key)}
      // The card it replaces had this key: the motion pass collapses one into the other
      data-flip={`card:${receipt.key}`}
      data-flip-kind="receipt"
      data-launched={receipt.launched.join(" ") || undefined}
      data-verb={receipt.verb}
      tabIndex={-1}
    >
      <span className="fp-card-bay">{bayNumber(receipt.seq) ?? "—"}</span>
      <svg className="fp-receipt-glyph" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
        {denied ? (
          <path d="M4.5 4.5 11.5 11.5M11.5 4.5 4.5 11.5" />
        ) : (
          <path d="M3.5 8.5 6.5 11.5 12.5 4.5" />
        )}
      </svg>
      <span className="fp-receipt-word">{verbWord(receipt.verb)}</span>{" "}
      <time className="fp-receipt-time" dateTime={new Date(receipt.at).toISOString()}>
        {clock(receipt.at)}
      </time>
      {receipt.subject && (
        <>
          {" · "}
          <span className="fp-receipt-subject">
            {receipt.agentWritten ? <AgentText text={receipt.subject} /> : receipt.subject}
          </span>
          {/* The one line has no room for the card's tag: it is said, not drawn */}
          {receipt.agentWritten && <span className="fp-visually-hidden"> (agent-written text)</span>}
        </>
      )}
    </li>
  );
}

export function NeedsYou({ approvals, stoppedRuns, now, allowedHosts, onOpenRun }: NeedsYouProps) {
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  const { decide } = approvals;

  // When each card was first seen; everything in the first read counts as already there
  const seen = useRef<Map<string, number> | null>(null);
  if (seen.current === null && approvals.view !== null) {
    seen.current = new Map(approvals.view.map((a) => [a.approval_id, -Infinity]));
  }
  // The Floor's clock only moves on a refresh; the turn colour ends on its own timer (§4.2 #8)
  const [clock, setClock] = useState(0);
  const at = Math.max(now, clock);
  let freshUntil = Infinity;
  const freshness = (key: string) => {
    if (seen.current === null) return false;
    if (!seen.current.has(key)) seen.current.set(key, at);
    const until = seen.current.get(key)! + FRESH_MS;
    if (until > at) freshUntil = Math.min(freshUntil, until);
    return until > at;
  };

  const onDecide = useCallback(
    async (key: string, action: DecisionAction) => {
      const card = document.getElementById(cardAnchorId(key));
      const hadFocus = card?.contains(document.activeElement) ?? false;
      const result = await decide(action);
      if (result.ok) {
        if (hadFocus) setFocusKey(key);
      }
      return result;
    },
    [decide]
  );

  // Say each new receipt once, in words (the live region exists before it changes): this tab's,
  // and one decided elsewhere. Those already decided at the first read are not news
  const { receipts: mine, decided: elsewhere } = approvals;
  const allReceipts = [...mine, ...elsewhere];
  const announced = useRef<Set<string> | null>(null);
  const loaded = approvals.view !== null;
  useEffect(() => {
    if (!loaded) return;
    const known = announced.current;
    const fresh = [...mine, ...elsewhere].filter((r) => !known?.has(r.key));
    announced.current = new Set([...(known ?? []), ...fresh.map((r) => r.key)]);
    const newest = known && fresh.sort((a, b) => b.at - a.at)[0];
    if (newest) setSaid(`${verbWord(newest.verb)}${newest.subject ? `: ${newest.subject}` : ""}`);
  }, [loaded, mine, elsewhere]);

  const decided = new Set(approvals.receipts.map((r) => r.key));
  const cards = approvals.pending.filter((a) => KNOWN_KINDS.has(a.kind));
  // A card under an id wins over a receipt of that id (newer flags on a run whose flags were
  // dismissed); otherwise a receipt holds while the server still lists what it decided
  const carded = new Set(cards.map((a) => a.approval_id));
  const listed = new Set([
    ...(approvals.view ?? []).filter((a) => a.status === "pending").map((a) => a.approval_id),
    ...stoppedRuns.map((r) => `stopped:${r.run_id}`),
  ]);
  const stopped = stoppedRuns.filter((r) => !decided.has(`stopped:${r.run_id}`));
  const entries: Entry[] = [
    ...cards.map((a): Entry => ({
      key: a.approval_id,
      // Flagged content is reviewed, never waited on: it goes last
      group: a.kind === "flagged_content" ? 2 : 0,
      at: a.created_at,
      card: "approval",
      approval: a,
    })),
    ...stopped.map((r): Entry => ({ key: `stopped:${r.run_id}`, group: 1, at: r.ended_at ?? r.created_at, card: "stopped", run: r })),
    ...allReceipts
      .filter((r) => !carded.has(r.key) && (listed.has(r.key) || now - r.at < RECEIPT_MS))
      .map((r): Entry => ({ key: r.key, group: r.key.startsWith("stopped:") ? 1 : r.key.startsWith("flag:") ? 2 : 0, at: r.createdAt, card: "receipt", receipt: r })),
  ].sort((a, b) => a.group - b.group || Date.parse(a.at) - Date.parse(b.at));

  const items = entries.map((e) =>
    e.card === "receipt" ? (
      <ReceiptRow key={e.key} receipt={e.receipt} focus={focusKey === e.key} />
    ) : (
      <li key={e.key} className="fp-cards-item" data-flip={`card:${e.key}`} data-flip-kind={e.card === "stopped" ? "stop-card" : "card"}>
        {e.card === "approval" ? (
          <ApprovalCard
            approval={e.approval}
            now={now}
            allowedHosts={allowedHosts}
            onDecide={(action) => onDecide(e.key, action)}
            onOpenRun={onOpenRun}
            fresh={freshness(e.key)}
          />
        ) : (
          <StoppedRunCard run={e.run} now={now} onDecide={(action) => onDecide(e.key, action)} onOpenRun={onOpenRun} />
        )}
      </li>
    )
  );
  useEffect(() => {
    if (freshUntil === Infinity) return;
    const t = window.setTimeout(() => setClock(Math.max(Date.now(), freshUntil)), Math.max(0, freshUntil - Date.now()));
    return () => window.clearTimeout(t);
  }, [freshUntil]);

  if (entries.length === 0) return null;
  return (
    <Section id="needs" label="Needs you" count={cards.length + stopped.length}>
      <ul className="fp-cards">{items}</ul>
      <p className="fp-visually-hidden" role="status">
        {said}
      </p>
    </Section>
  );
}
