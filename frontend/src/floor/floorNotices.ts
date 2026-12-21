import { useEffect, useMemo, useRef } from "react";
import type { ApprovalView, RunView } from "../api/types";
import type { DesktopNotice } from "../hooks/useAttentionNotifications";
import { bayNumber } from "./floorModel";
import { repoLabel } from "./runsModel";

/**
 * What the Floor's desktop notifications say (#260, spec §2.10): a run needs the owner (a card in
 * Needs you, or a run that stopped and can be tried again) and a run shipped. Built only from
 * structured, server-built fields (the bay number, the repo, the PR number, the card's kind):
 * an agent's question, reason or summary is untrusted and may carry a pasted secret, so it stays
 * on the Floor behind the quotation rule and never reaches the notification centre.
 */
export interface FloorNotice extends DesktopNotice {
  /** What a click opens: the card in Needs you, or the run's bay. */
  open: { card: string } | { run: string };
}

/** Strips markup characters and control codes, and caps the length of an identifier. */
function plain(value: string): string {
  return value
    .replace(/[\u0000-\u001f\u007f<>]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 64);
}

const where = (repo: string | null) => (repo ? plain(repoLabel(repo)) : "A repo");
const who = (seq: number | null) => (seq === null ? "A run" : `Run ${bayNumber(seq)}`);

const ASKS: Record<ApprovalView["kind"], string> = {
  command: "a command is waiting for you to allow or deny it.",
  tool_write: "a change is waiting for you to allow or deny it.",
  question: "the agent asked you a question.",
  flagged_content: "flagged content is waiting for your review.",
  run_proposal: "the agent proposed a run. Approve it to start.",
};

const needsYou = (key: string, seq: number | null, repo: string | null, ask: string): FloorNotice => ({
  key,
  title: `PartyFact · ${who(seq)} needs you`,
  body: `${where(repo)}: ${ask}`,
  once: false,
  open: { card: key },
});

export function floorNotices({
  cards,
  stoppedAsks,
  shipped,
}: {
  /** Pending approvals with a card in Needs you. */
  cards: readonly ApprovalView[];
  stoppedAsks: readonly RunView[];
  /** Runs that opened their pull request while this session watched. */
  shipped: readonly RunView[];
}): FloorNotice[] {
  return [
    ...cards.map((a) => needsYou(a.approval_id, a.seq, a.repo, ASKS[a.kind])),
    ...stoppedAsks.map((r) => needsYou(`stopped:${r.run_id}`, r.seq, r.repo, "it stopped and can be tried again.")),
    ...shipped.flatMap((r): FloorNotice[] =>
      r.pr
        ? [{ key: `shipped:${r.run_id}`, title: `PartyFact · ${who(r.seq)} shipped`, body: `${where(r.repo)}: pull request #${r.pr.number} opened.`, once: true, open: { run: r.run_id } }]
        : []
    ),
  ];
}

/**
 * The Floor's notices for the views it holds. A ship is a run this session saw without a pull
 * request that now has one: an old shipped run back on the server's newest page (another PR
 * closed) never counts. The first read only learns the runs, like the live region.
 */
export function useFloorNotices({
  runs,
  cards,
  stoppedAsks,
}: {
  runs: readonly RunView[] | undefined;
  cards: readonly ApprovalView[];
  stoppedAsks: readonly RunView[];
}): FloorNotice[] {
  const unshipped = useRef(new Set<string>());
  const notices = useMemo(() => {
    const seen = unshipped.current;
    const landed = (runs ?? []).filter((r) => r.pr !== null && seen.has(r.run_id));
    return floorNotices({ cards, stoppedAsks, shipped: landed });
  }, [runs, cards, stoppedAsks]);
  useEffect(() => {
    for (const r of runs ?? []) if (r.pr === null) unshipped.current.add(r.run_id);
  }, [runs]);
  return notices;
}
