import { useId, useMemo } from "react";
import {
  runsToEventModel,
  type LiveEventRow,
  type LiveFactoryInput,
  type LiveMarkKind,
  type LiveRunInput,
} from "../eventAdapters/runsToEventModel";
import { EventDisplay } from "../home/eventDisplay/EventDisplay";
import { AGENT_LABEL, type Agent, type EventRun } from "../home/eventDisplay/model";
import { ChevronIcon } from "./Icons";
// The detector's marks and the .pf-tokens palette live in home.css; do not rely on Home's import
import "../home/home.css";

export interface LiveEventStripProps {
  runs: readonly LiveRunInput[];
  factories: readonly LiveFactoryInput[];
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
}

const LINE_CLASS: Record<Agent, string> = {
  claude: "pf-det-run pf-det-run-claude",
  codex: "pf-det-run pf-det-run-codex",
};

const STATUS_CLASS: Record<EventRun["state"], string> = {
  running: "codaf-live-status",
  drafted: "codaf-live-status is-drafted",
  landed: "codaf-live-status is-landed",
  stopped: "codaf-live-status is-stopped",
};

/** The head's tally, in the encoding's order. */
const TALLY: Record<EventRun["state"], string> = {
  running: "in flight",
  drafted: "waiting for you",
  landed: "landed",
  stopped: "stopped",
};

const MARK_CLASS: Record<LiveMarkKind, string> = {
  hook_denied: "codaf-live-key",
  judge_blocked: "codaf-live-key",
  judge_flagged: "codaf-live-key is-flag",
};

/** The run's line as the detector draws it, for the list's legend. */
function Swatch({ row }: { row: LiveEventRow }) {
  const line =
    row.mark === "drafted" ? `${LINE_CLASS[row.agent]} pf-det-run-drafted` : LINE_CLASS[row.agent];
  return (
    <svg className="codaf-live-swatch" viewBox="0 0 40 18" aria-hidden="true" focusable="false">
      <path className={line} d="M2 9H24" />
      {row.mark === "landed" && <rect className="pf-det-hit" x="27" y="3" width="11" height="12" />}
      {row.mark === "stopped" && (
        <rect className="pf-det-halt" x="27" y="3" width="11" height="12" />
      )}
    </svg>
  );
}

/**
 * The workstation's live event display (#169, design spec §14): every run in `/api/runs` drawn on
 * the detector by `runsToEventModel`, with a text list beside it that says the same facts. The
 * detector is the `role="img"` named in words; the list is its fallback. It replaces the Factory
 * Topology strip. Its `--pf-*` colours come from `.pf-tokens`, so it re-themes with the page.
 */
export function LiveEventStrip({
  runs,
  factories,
  collapsed = false,
  onToggleCollapsed,
}: LiveEventStripProps) {
  const bodyId = useId();
  const { model, rows, omitted } = useMemo(
    () => runsToEventModel(runs, factories),
    [runs, factories],
  );
  // A live refresh hands over new arrays holding the same runs: keep the same model object, so
  // the detector (and its WebGL scene) only redraws when a mark actually changes
  const modelKey = JSON.stringify(model);
  const stableModel = useMemo(() => model, [modelKey]);

  const count = rows.length + omitted;
  const tally = (Object.keys(TALLY) as EventRun["state"][])
    .map((mark) => [rows.filter((r) => r.mark === mark).length, TALLY[mark]] as const)
    .filter(([n]) => n > 0)
    .map(([n, words]) => `${n} ${words}`);
  const summary =
    count === 0
      ? "No runs yet"
      : [
          `${count} ${count === 1 ? "run" : "runs"}${omitted ? `, newest ${rows.length} drawn` : ""}`,
          ...tally,
        ].join(" · ");

  return (
    <section
      className={collapsed ? "codaf-live pf-tokens is-collapsed" : "codaf-live pf-tokens"}
      aria-label="Live event"
      data-testid="live-event"
    >
      {collapsed ? (
        <p className="codaf-live-head" data-testid="live-event-summary">
          <strong>Live event</strong>
          <span>{summary}</span>
        </p>
      ) : (
        <div className="codaf-live-body" id={bodyId}>
          <div className="codaf-live-detector">
            <EventDisplay model={stableModel} />
          </div>
          <div className="codaf-live-readout">
            <p className="codaf-live-head">
              <strong>Live event</strong>
              {/* With no runs the note below says it */}
              {count > 0 && <span>{summary}</span>}
            </p>
            {rows.length === 0 ? (
              <p className="codaf-live-empty" data-testid="live-event-empty">
                No runs yet. Each approved run draws one line here.
              </p>
            ) : (
              // Focusable: on a phone the list scrolls inside the strip
              <ul className="codaf-live-list" aria-label="Runs in the live event" tabIndex={0}>
                {rows.map((row) => (
                  <li key={row.runId} className="codaf-live-row" data-run={row.runId}>
                    <Swatch row={row} />
                    <span className="codaf-live-run codaf-mono">{row.runId}</span>
                    <span className="codaf-live-meta">
                      {AGENT_LABEL[row.agent]}
                      {row.issueNumber !== null && ` · #${row.issueNumber}`}
                    </span>
                    <span className={STATUS_CLASS[row.mark]}>{row.status}</span>
                    {row.marks.map((m) => (
                      <span key={m.key} className="codaf-live-mark">
                        <span className={MARK_CLASS[m.kind]}>{m.key}</span>
                        {m.text}
                      </span>
                    ))}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
      {onToggleCollapsed && (
        <button
          type="button"
          className="btn-ghost btn-icon codaf-live-toggle"
          aria-expanded={!collapsed}
          aria-controls={collapsed ? undefined : bodyId}
          aria-label={collapsed ? "Show live event" : "Hide live event"}
          data-testid="live-event-toggle"
          onClick={onToggleCollapsed}
        >
          <ChevronIcon size={14} direction={collapsed ? "down" : "up"} />
        </button>
      )}
    </section>
  );
}
