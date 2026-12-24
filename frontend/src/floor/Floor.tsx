import { useEffect, useMemo, useRef } from "react";
import type { FloorStatsView, RunsView, RunView } from "../api/types";
import type { Session } from "../state/useSession";
import { ArchiveLink } from "./ArchiveAction";
import { asksOwner, idleChat } from "./floorModel";
import { floorHash, parseFloorHash } from "./floorRoute";
import { SectionBelt } from "./Conveyor";
import { anyBeltMoving } from "./conveyorModel";
import { RepoBar } from "./RepoBar";
import { RepoLane } from "./RepoLane";
import { RunBay, type HoldLift } from "./RunBay";
import { RunBayLookup } from "./RunFeed";
import { RunTerminalContext } from "./RunTerminal";
import { ShippedList, StoppedList, WorkingBays, type ListContext } from "./RunLists";
import { bayLabel, lanesOf, orderRepos, type GitHubState, type RepoCounts } from "./runsModel";
import { Section } from "./Section";
import { laneScale } from "./statusChartModel";
import { ShippedRow, StoppedRow } from "./ShippedRow";
import type { FloorRouteState } from "./useFloorRoute";
import { useBayActions, useFocusedRun, useRunAnnouncer, useShippedHistory } from "./useFloorRuns";
import "./runs.styles.css";
// Last: the motion pass's sheet layers over the runs surface's
import { FloorMotion } from "./FloorMotion";

/** Shipped is the history: the newest few, then "Show all" (spec §2.3). */
const SHIPPED_PREVIEW = 5;

/**
 * The runs surface (Floorplan spec §2.3, #209), under the Next line and Needs you. Grouped by
 * status (the default): Working bays, the Shipped ledger, the folded Stopped list. Grouped by
 * repo: one lane per repo with its own counts. Across two or more repos the repo bar filters
 * the runs; Needs you sits above it and is never filtered (D1). A focused run
 * (`#floor/run/<id>`) expands in place, or on its own above the lists when it is not one of
 * them; Escape closes it.
 *
 * The three lists come from `floorModel` (one definition of the sections for the whole Floor);
 * the repo filter applies here.
 */
export interface FloorProps {
  session: Session;
  view: RunsView | null;
  /** `GET /api/floor/stats` (#320): each lane's shipped days; null while it is not read. */
  stats?: FloorStatsView | null;
  /** Each repo's counts as these sections draw them (`floorModel`). */
  repos: RepoCounts[];
  working: RunView[];
  shipped: RunView[];
  stopped: RunView[];
  route: FloorRouteState;
  now: number;
  allowedHosts: readonly string[];
  /** `ConnectionsView.github.state`: what a run held for GitHub says it needs (#258). */
  github?: GitHubState | null;
  /**
   * The last read of the runs failed (#269): an empty list is then unknown, not "none", and
   * says so with Try again.
   */
  runsFailed?: boolean;
  /** The attempts each run retried or resumed (`floorModel.earlier`): one bay per chain (#293). */
  earlier?: ReadonlyMap<string, readonly RunView[]>;
  /** PartyFact can't be reached: the view is the last good read, so the conveyors hold (#293). */
  unreachable?: boolean;
  /** Lift a queued run's hold from its bay (#302): the Next line's own sign-in, connect or resume. */
  onLift?: (kind: HoldLift) => void;
}

/** An empty list the Floor could not read: what happened and the next step, never "none". */
function Unread({ onRetry }: { onRetry?: () => void }) {
  return (
    <p className="fp-empty" data-unread="">
      {"Couldn't read the runs."}
      {onRetry && (
        <>
          {" "}
          <button type="button" className="fp-text-btn" onClick={onRetry}>
            Try again
          </button>
        </>
      )}
    </p>
  );
}

export function Floor({ session, view, stats = null, repos: counts, working, shipped, stopped, route, now, allowedHosts, github, runsFailed = false, earlier, unreachable = false, onLift }: FloorProps) {
  const { focusedRunId, repoFilter, group, navigate } = route;
  const actions = useBayActions(session);
  const history = useShippedHistory();
  const said = useRunAnnouncer(view?.runs);
  const live = useRef<HTMLParagraphElement | null>(null);
  const repos = useMemo(() => orderRepos(counts), [counts]);
  const scale = useMemo(() => laneScale(stats), [stats]);
  // Open terminal (#349): a secure-code sign-in that ended is signed in again as the Next line
  // does; Take control's ticket POST (#350) carries the session's CSRF token
  const terminal = useMemo(
    () => ({ onSignIn: onLift ? () => onLift("sign_in") : undefined, csrfToken: session.csrfToken }),
    [onLift, session.csrfToken]
  );
  const bayOf = useMemo(() => {
    const seqs = new Map((view?.runs ?? []).map((r) => [r.run_id, r.seq]));
    return (runId: string) => seqs.get(runId) ?? null;
  }, [view?.runs]);

  const inRepo = (list: RunView[]) => (repoFilter ? list.filter((r) => r.repo === repoFilter) : list);
  const groups = { working: inRepo(working), shipped: inRepo(shipped), stopped: inRepo(stopped) };
  // On screen means drawn by a list, including the older Shipped pages each list has loaded
  // (status: the filter's scope; repo: every lane's own), so a run is never drawn twice
  const laneScopes = repoFilter ? [repoFilter] : repos.map((r) => r.repo);
  const paged = group === "repo" ? laneScopes.flatMap((scope) => history.older(scope)) : history.older(repoFilter ?? "");
  const onScreen = [...groups.working, ...groups.shipped, ...paged, ...groups.stopped].some((r) => r.run_id === focusedRunId);
  // An attempt a newer one carries (#293) is in the view but on no list: it opens alone from
  // the view, with no read of its own, and closing it goes back to the bay that carries it
  const carrier = useMemo(() => {
    const heads = new Map<string, string>();
    for (const [head, runs] of earlier ?? []) for (const r of runs) heads.set(r.run_id, head);
    return heads;
  }, [earlier]);
  const carried = !onScreen && carrier.has(focusedRunId ?? "") ? view?.runs.find((r) => r.run_id === focusedRunId) : undefined;
  const read = useFocusedRun(focusedRunId, onScreen || carried !== undefined, view);
  const orphan = carried ? { run: carried, missing: false, failed: false } : read;
  const focus = (runId: string | null) => navigate({ focusedRunId: runId ?? carrier.get(focusedRunId ?? "") ?? null });

  useEffect(() => {
    if (!focusedRunId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || document.querySelector("[role=dialog]")) return;
      navigate({ focusedRunId: carrier.get(focusedRunId) ?? null });
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [focusedRunId, navigate, carrier]);

  const ctx: ListContext = {
    now,
    allowedHosts,
    focusedRunId,
    busyRunId: actions.busyRunId,
    showRepo: true,
    github,
    earlier,
    unreachable,
    onFocus: focus,
    onLift,
    onCancel: actions.cancel,
    onRetry: actions.retry,
    onCloseChat: actions.closeChat,
    onMessage: actions.message,
    // An archived run leaves the Floor, older Shipped pages included; its open bay closes, and
    // focus goes to the Archive link (the row it was on is gone)
    onArchive: (run) =>
      actions.archive(run, (ids) => {
        history.forget(ids);
        if (ids.includes(parseFloorHash(window.location.hash).route.focusedRunId ?? "")) navigate({ focusedRunId: null });
        window.setTimeout(() => document.querySelector<HTMLElement>(".fp-archive-link")?.focus(), 0);
      }),
  };
  const archiveLink = (
    <ArchiveLink total={view?.archived_total} href={floorHash({ ...route, focusedRunId: null, overlay: null, archive: true })} />
  );

  const asking = groups.working.filter((r) => asksOwner(r) !== null).length;
  // An open chat whose worker waits is drawn under Working but not counted as working (#316)
  const chatting = groups.working.filter(idleChat).length;
  const notes = [
    ...(asking > 0 ? [`${asking} ${asking === 1 ? "needs" : "need"} you`] : []),
    ...(chatting > 0 ? [`${chatting} ${chatting === 1 ? "chat" : "chats"} open`] : []),
  ];
  const filtered = repoFilter ? repos.find((r) => r.repo === repoFilter) : null;
  const shippedTotal = repoFilter ? (filtered?.shipped ?? 0) : (view?.shipped_total ?? 0);

  return (
    <RunBayLookup.Provider value={bayOf}>
    <RunTerminalContext.Provider value={terminal}>
      {/* A filter always keeps its bar, so a repo that has gone can still be cleared with All */}
      {(repos.length >= 2 || repoFilter) && (
        <RepoBar
          repos={repos}
          selected={repoFilter}
          group={group}
          onSelect={(repo) => navigate({ repoFilter: repo })}
          onGroup={(g) => navigate({ group: g })}
        />
      )}

      {focusedRunId && !onScreen && (
        <section className="fp-section fp-focus-alone" aria-label="Focused run" data-flip="section:focus" data-flip-kind="section">
          {orphan.run?.archived_at ? (
            // Reached by its id (Back, a link): it is not on the Floor, so say where it is
            <p className="fp-empty">
              {`Run ${bayLabel(orphan.run.seq)} is in the Archive. `}
              <a className="fp-text-btn" href={floorHash({ ...route, focusedRunId: null, overlay: null, archive: true })}>
                Open the Archive
              </a>{" "}
              <button type="button" className="fp-text-btn" onClick={() => navigate({ focusedRunId: null })}>
                Close
              </button>
            </p>
          ) : orphan.run ? (
            <ul className="fp-rows">
              <OrphanBay run={orphan.run} ctx={ctx} />
            </ul>
          ) : (
            (orphan.missing || orphan.failed) && (
              <p className="fp-empty">
                {orphan.missing ? "That run isn't here any more." : "Couldn't load that run."}{" "}
                <button type="button" className="fp-text-btn" onClick={() => navigate({ focusedRunId: null })}>
                  Close
                </button>
              </p>
            )
          )}
        </section>
      )}

      {group === "repo" ? (
        <>
          {lanesOf(repoFilter ? repos.filter((r) => r.repo === repoFilter) : repos, groups).map((lane) => (
            <RepoLane key={lane.repo.repo} lane={lane} ctx={ctx} history={history} stats={stats} scale={scale} />
          ))}
          {runsFailed && repos.length === 0 && <Unread onRetry={() => void session.refreshAll()} />}
          {archiveLink}
        </>
      ) : (
        <>
          <Section
            id="working"
            label="Working"
            // A bay that needs the owner (a sign-in, GitHub, an approval) is counted as that, not
            // as working (#302): the count is what works, the note what waits on the owner
            count={runsFailed && groups.working.length === 0 ? null : groups.working.length - asking - chatting}
            note={notes.length ? notes.join(" · ") : null}
            adornment={<SectionBelt moving={!unreachable && anyBeltMoving(groups.working, now)} />}
          >
            {groups.working.length > 0 ? (
              <WorkingBays runs={groups.working} ctx={ctx} />
            ) : runsFailed ? (
              <Unread onRetry={() => void session.refreshAll()} />
            ) : (
              <p className="fp-empty">Nothing is running.</p>
            )}
          </Section>
          <Section id="shipped" label="Shipped" count={runsFailed && groups.shipped.length === 0 ? null : shippedTotal}>
            {groups.shipped.length === 0 ? (
              runsFailed ? <Unread /> : <p className="fp-empty">Pull requests land here.</p>
            ) : (
              <ShippedList
                scope={repoFilter ?? ""}
                runs={groups.shipped}
                total={Math.max(shippedTotal, groups.shipped.length)}
                firstCursor={repoFilter ? null : (view?.shipped_cursor ?? null)}
                preview={SHIPPED_PREVIEW}
                history={history}
                ctx={ctx}
              />
            )}
            {archiveLink}
          </Section>
          <StoppedList runs={groups.stopped} ctx={ctx} flip="stopped" />
        </>
      )}

      <p className="fp-visually-hidden" aria-live="polite" ref={live}>
        {said}
      </p>
      {/* Plays what each commit changed on the column, Needs you included (§4.2) */}
      <FloorMotion anchor={live} view={`${focusedRunId ?? ""}|${repoFilter ?? ""}|${group}`} />
    </RunTerminalContext.Provider>
    </RunBayLookup.Provider>
  );
}

/** A focused run that is not on one of the lists: drawn the way its section would draw it. */
function OrphanBay({ run, ctx }: { run: RunView; ctx: ListContext }) {
  const props = {
    run,
    now: ctx.now,
    allowedHosts: ctx.allowedHosts,
    focused: true,
    showRepo: true,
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
  };
  if (run.pr) return <ShippedRow {...props} />;
  if (run.can_cancel) return <RunBay {...props} />;
  return <StoppedRow {...props} />;
}
