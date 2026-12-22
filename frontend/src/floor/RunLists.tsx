import { useState } from "react";
import type { RunView } from "../api/types";
import type { BayHandlers } from "./RunBay";
import { RunBay } from "./RunBay";
import { ShippedRow, StoppedRow } from "./ShippedRow";
import type { GitHubState } from "./runsModel";
import type { ShippedHistory } from "./useFloorRuns";
import "./runs.styles.css";

/**
 * The lists the runs surface is made of (Floorplan spec §2.3): the Working bays, the Shipped
 * ledger with its "Show all" history, and the folded Stopped list. The same lists fill a repo
 * lane, without the repo on each row.
 */

export interface ListContext extends Omit<BayHandlers, "busy"> {
  now: number;
  allowedHosts: readonly string[];
  focusedRunId: string | null;
  busyRunId: string | null;
  showRepo: boolean;
  github?: GitHubState | null;
  /** The attempts each run retried or resumed, by run id (`floorModel.earlier`, #293). */
  earlier?: ReadonlyMap<string, readonly RunView[]>;
  unreachable?: boolean;
}

const bayProps = (run: RunView, ctx: ListContext) => ({
  run,
  now: ctx.now,
  allowedHosts: ctx.allowedHosts,
  focused: ctx.focusedRunId === run.run_id,
  showRepo: ctx.showRepo,
  github: ctx.github,
  earlier: ctx.earlier?.get(run.run_id),
  unreachable: ctx.unreachable,
  onFocus: ctx.onFocus,
  onLift: ctx.onLift,
  onCancel: ctx.onCancel,
  onRetry: ctx.onRetry,
  onArchive: ctx.onArchive,
  onCloseChat: ctx.onCloseChat,
  onMessage: ctx.onMessage,
  busy: ctx.busyRunId === run.run_id,
});

export function WorkingBays({ runs, ctx }: { runs: RunView[]; ctx: ListContext }) {
  return (
    <ul className="fp-rows">
      {runs.map((r) => (
        <RunBay key={r.run_id} {...bayProps(r, ctx)} />
      ))}
    </ul>
  );
}

const newestFirst = (a: RunView, b: RunView) => b.seq - a.seq;

/**
 * The newest `preview` shipped runs, then "Show all N" (N is the scope's real total, past the
 * page on screen). Expanding pages in what is not loaded yet, a page at a time.
 */
export function ShippedList({
  scope,
  runs,
  total,
  firstCursor,
  preview,
  history,
  ctx,
}: {
  /** "" for every repo, else the lane's repo. */
  scope: string;
  runs: RunView[];
  total: number;
  /** Where the next page starts when the scope's first page is already on screen. */
  firstCursor: string | null;
  preview: number;
  history: ShippedHistory;
  ctx: ListContext;
}) {
  const [all, setAll] = useState(false);
  const seen = new Set(runs.map((r) => r.run_id));
  const merged = [...runs, ...history.older(scope).filter((r) => !seen.has(r.run_id))].sort(newestFirst);
  const more = history.hasMore(scope, scope === "" ? firstCursor !== null : merged.length < total);
  let shown = all ? merged : merged.slice(0, preview);
  // A focused run is never hidden behind "Show all"
  const focused = merged.find((r) => r.run_id === ctx.focusedRunId);
  if (focused && !shown.includes(focused)) shown = [...shown, focused];

  const expand = () => {
    setAll(true);
    if (more) history.load(scope, firstCursor);
  };

  return (
    <>
      <ul className="fp-rows">
        {shown.map((r) => (
          <ShippedRow key={r.run_id} {...bayProps(r, ctx)} />
        ))}
      </ul>
      {!all && total > shown.length && (
        <button type="button" className="fp-text-btn fp-list-more" aria-expanded={false} onClick={expand}>
          {`Show all ${total}`}
        </button>
      )}
      {all && more && (
        <button type="button" className="fp-text-btn fp-list-more" disabled={history.loading(scope)} onClick={() => history.load(scope, firstCursor)}>
          {history.loading(scope) ? "Loading…" : "Show older"}
        </button>
      )}
      {all && !more && merged.length > preview && (
        <button type="button" className="fp-text-btn fp-list-more" aria-expanded onClick={() => setAll(false)}>
          Show fewer
        </button>
      )}
    </>
  );
}

/** Failed runs the owner has seen, cancelled runs and closed pull requests, folded at the bottom. */
export function StoppedList({ runs, ctx, flip }: { runs: RunView[]; ctx: ListContext; flip?: string }) {
  const holdsFocus = runs.some((r) => r.run_id === ctx.focusedRunId);
  const [open, setOpen] = useState(holdsFocus);
  if (runs.length === 0) return null;
  return (
    <details className="fp-stopped" data-flip={flip} open={open || holdsFocus} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="fp-stopped-head">
        <svg className="fp-chevron" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
          <path d="M3.5 2.5 6 5 3.5 7.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
        </svg>
        <span className="fp-label">Stopped</span>
        <span className="fp-count">{runs.length}</span>
      </summary>
      <ul className="fp-rows">
        {runs.map((r) => (
          <StoppedRow key={r.run_id} {...bayProps(r, ctx)} />
        ))}
      </ul>
    </details>
  );
}
