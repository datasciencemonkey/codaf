import { useId } from "react";
import type { RunView } from "../api/types";
import { parseEvidence } from "../runs/evidence";
import { ArchiveAction, DetailActions } from "./ArchiveAction";
import { BayAction, BayNumber, BayOpen, BayWhen, rowClick, useBayFocus, type BayProps } from "./RunBay";
import { RunDetail } from "./RunDetail";
import { OutLink, PrState, safeUrl } from "./RunLinks";
import { bayLabel, trackOf } from "./runsModel";
import { StateMark } from "./StateMark";
import "./runs.styles.css";

/**
 * The ledger (Floorplan spec §2.3): one line per finished run. A shipped run shows its pull
 * request (and, once GitHub says so, merged or closed), its evidence pack (a download, only when
 * it is this run's own evidence route) and the pack's verdict; a stopped one says where it stopped and offers Try again. Expanded, both
 * open the same `RunDetail` as a working bay: the finished Cell, the outcome and the activity.
 */

function DownArrow() {
  return (
    <svg className="fp-out" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
      <path d="M5 2v6M2.5 5.5 5 8l2.5-2.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
    </svg>
  );
}

function LedgerRow({ run, now, allowedHosts, focused, showRepo, onFocus, onCancel, onRetry, onArchive, busy, kind }: BayProps & { kind: "shipped" | "stopped" }) {
  const detailId = useId();
  const { rowRef, detailRef } = useBayFocus(focused);
  const track = trackOf(run, now);
  const pr = run.pr ? safeUrl(run.pr.url, allowedHosts) : null;
  const pack = parseEvidence(run.evidence, run.run_id);
  const verdict = pack?.status === "built" ? pack.pwaf.overall : null;
  const action = <BayAction run={run} onCancel={onCancel} onRetry={onRetry} busy={busy} />;
  return (
    <li
      ref={rowRef}
      className="fp-row fp-run fp-run-ledger"
      data-run-id={run.run_id}
      data-flip={`run:${run.run_id}`}
      data-flip-kind={kind}
      data-state={run.state}
      data-agent={run.agent}
      data-focused={focused || undefined}
      onClick={rowClick(run.run_id, focused, onFocus)}
    >
      <BayNumber seq={run.seq} />
      {/* In Shipped the section is the word; in Stopped each row says which kind of stop */}
      <StateMark mark={track.mark} word={kind === "shipped" ? "Shipped" : track.caption} showWord={kind === "stopped"} />
      <BayOpen run={run} showRepo={showRepo} focused={focused} detailId={detailId} onFocus={onFocus} />
      <span className="fp-run-out">
        {kind === "shipped" && run.pr && (pr ? <OutLink href={pr}>{`PR #${run.pr.number}`}</OutLink> : <span>{`PR #${run.pr.number}`}</span>)}
        {kind === "shipped" && <PrState pr={run.pr} />}
        {kind === "shipped" && pack?.zip_url && (
          <a className="fp-run-link" href={pack.zip_url} download aria-label={`Evidence pack for run ${bayLabel(run.seq)} (download)`}>
            Evidence
            <DownArrow />
          </a>
        )}
        {verdict && (
          <span className="fp-verdict" data-verdict={verdict}>
            {verdict}
          </span>
        )}
        {kind === "stopped" && !focused && action}
      </span>
      <BayWhen run={run} now={now} focused={focused} at={run.ended_at ?? run.last_event_at} onFocus={onFocus} />
      {focused && (
        <RunDetail
          id={detailId}
          ref={detailRef}
          run={run}
          now={now}
          allowedHosts={allowedHosts}
          action={
            <DetailActions>
              {action}
              <ArchiveAction run={run} onArchive={onArchive} busy={busy} />
            </DetailActions>
          }
        />
      )}
      {/* The ship's one Lava hairline (§4.2 #12): invisible at rest, swept once when the run lands */}
      {kind === "shipped" && <span className="fp-ship-sweep" aria-hidden="true" />}
    </li>
  );
}

export function ShippedRow(props: BayProps) {
  return <LedgerRow {...props} kind="shipped" />;
}

export function StoppedRow(props: BayProps) {
  return <LedgerRow {...props} kind="stopped" />;
}
