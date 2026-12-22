import { useId, useMemo, useState } from "react";
import type { FloorStatsView } from "../api/types";
import { OutArrow, safeUrl } from "./RunLinks";
import { ShippedList, StoppedList, WorkingBays, type ListContext } from "./RunLists";
import { repoLabel, type Lane } from "./runsModel";
import { LaneStatusChart } from "./StatusChart";
import { statusChart } from "./statusChartModel";
import type { ShippedHistory } from "./useFloorRuns";
import "./runs.styles.css";

/** The two newest shipped runs in a lane, then "Show all N" (spec §2.3). */
const LANE_SHIPPED = 2;

/**
 * One repo's lane (Floorplan spec §2.3 Sketch B, D1): a header with the repo (a link to it)
 * and its own small status chart (#320), then its working bays, its newest shipped runs and its stopped ones, with
 * the repo left off every row. A lane with nothing needing the owner and nothing working starts
 * folded to its header; a lane holding the focused run is always open.
 */
export function RepoLane({
  lane,
  ctx,
  history,
  stats,
  scale,
}: {
  lane: Lane;
  ctx: Omit<ListContext, "showRepo">;
  history: ShippedHistory;
  /** `GET /api/floor/stats` (#320): this repo's shipped days are read from it; null while unread. */
  stats: FloorStatsView | null;
  /** The tallest day of any repo: every lane's chart is on this one scale. */
  scale: number;
}) {
  const [collapsed, setCollapsed] = useState(lane.startsCollapsed);
  const bodyId = useId();
  const headId = useId();
  const { repo } = lane;
  const holdsFocus = [...lane.working, ...lane.shipped, ...lane.stopped].some((r) => r.run_id === ctx.focusedRunId);
  const open = !collapsed || holdsFocus;
  const href = safeUrl(repo.repo_url, ctx.allowedHosts);
  const inLane = { ...ctx, showRepo: false };
  const chart = useMemo(
    () => statusChart({ working: lane.working, needsYou: repo.needs_you, stats, now: ctx.now, repo: repo.repo }),
    // Not ctx.now: the clock only picks which days to leave blank while the stats are unread
    [lane.working, repo.needs_you, repo.repo, stats]
  );
  return (
    <section className="fp-lane" data-lane={repo.repo} data-flip={`lane:${repo.repo}`} data-flip-kind="section" aria-labelledby={headId}>
      <h2 className="fp-lane-head" id={headId}>
        <button type="button" className="fp-lane-toggle" aria-expanded={open} aria-controls={bodyId} onClick={() => setCollapsed(open)}>
          <svg className="fp-chevron" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
            <path d="M3.5 2.5 6 5 3.5 7.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
          </svg>
          <span className="fp-lane-name">{repoLabel(repo.repo)}</span>
        </button>
        {href && (
          <a className="fp-lane-link" href={href} target="_blank" rel="noopener noreferrer" aria-label={`${repoLabel(repo.repo)} on GitHub (opens in a new tab)`}>
            <OutArrow />
          </a>
        )}
        <span className="fp-section-rule" aria-hidden="true" />
        <LaneStatusChart model={chart} max={scale} />
      </h2>
      {open && (
        <div id={bodyId} className="fp-lane-body">
          {lane.working.length > 0 && <WorkingBays runs={lane.working} ctx={inLane} />}
          {lane.shipped.length > 0 && (
            <ShippedList scope={repo.repo} runs={lane.shipped} total={Math.max(repo.shipped, lane.shipped.length)} firstCursor={null} preview={LANE_SHIPPED} history={history} ctx={inLane} />
          )}
          <StoppedList runs={lane.stopped} ctx={inLane} />
          {lane.working.length + lane.shipped.length + lane.stopped.length === 0 && (
            <p className="fp-empty">{repo.needs_you > 0 ? "Its runs are waiting for you in Needs you." : "Nothing here right now."}</p>
          )}
        </div>
      )}
    </section>
  );
}
