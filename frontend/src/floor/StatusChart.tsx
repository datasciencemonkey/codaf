import { memo, useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { RunView } from "../api/types";
import { MarkShape, stateMarkOf, type MarkKind } from "./StateMark";
import { chartSummary, type ChartDay, type StatusChartModel } from "./statusChartModel";
import "./statusChart.styles.css";

/**
 * The status chart (#320): a tally, not a dashboard. At the top of the Floor, under the Next
 * line: every run at work is its own state mark (in its agent's colour, as on its row), every
 * thing that needs the owner a waiting ring, every pull request shipped today a square; then
 * the last seven days, one block per pull request stacked on the day it shipped. The same,
 * smaller, stands in each repo lane's header (`LaneStatusChart`).
 *
 * Ink only (today in Ink, the days before in Ink Muted), no Lava, no box. What is not read is
 * a dash or a dashed hairline, never a zero.
 */

/** At most this many marks in a row, then "+N". */
const ROW_CAP = 14;
const LANE_CAP = 5;

const dayName = (d: ChartDay) => (d.today ? "Today" : d.label);
const dayWords = (d: ChartDay) => `${dayName(d)}: ${d.shipped === null ? "not read" : `${d.shipped} shipped`}`;
/** A count the Floor has not read is a dash, never a zero (as a section's count, #269). */
const shown = (n: number | null) => n ?? "–";

/* ---------------------------------------------------------------- marks */

interface UnitMark {
  mark: MarkKind;
  agent?: string;
}

/** A state mark at any size, off the Floor's own 16 px drawings (`StateMark.tsx`). */
function Unit({ mark, agent, size }: UnitMark & { size: number }) {
  return (
    <svg className="fp-sc-unit" data-mark={mark} data-agent={agent} viewBox="0 0 16 16" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true" focusable="false">
      <MarkShape mark={mark} />
    </svg>
  );
}

function Units({ marks, cap, size = 16 }: { marks: UnitMark[]; cap: number; size?: number }) {
  const drawn = marks.length > cap ? marks.slice(0, cap - 1) : marks;
  return (
    <span className="fp-sc-units" aria-hidden="true">
      {drawn.map((u, i) => (
        <Unit key={i} size={size} {...u} />
      ))}
      {marks.length > drawn.length && <span className="fp-sc-more">{`+${marks.length - drawn.length}`}</span>}
    </span>
  );
}

const workingMarks = (runs: readonly RunView[]): UnitMark[] => runs.map((r) => ({ mark: stateMarkOf(r.state).mark, agent: r.agent }));
const repeat = (n: number | null, mark: MarkKind): UnitMark[] => Array.from({ length: n ?? 0 }, () => ({ mark }));

/* ---------------------------------------------------------------- the seven days */

/**
 * One block per pull request, stacked on its day. A block that was not there at the last
 * drawing (a run shipped) drops in once; nothing moves otherwise.
 */
function Blocks({
  m,
  max = m.max,
  mini = false,
  picked = null,
  onHover,
  onPin,
}: {
  m: StatusChartModel;
  max?: number;
  mini?: boolean;
  /** The day being read out. */
  picked?: number | null;
  /** The pointer is over a day, or has left them. */
  onHover?: (day: number | null) => void;
  /** A day was clicked or tapped. */
  onPin?: (day: number) => void;
}) {
  const slot = mini ? 7 : 24;
  const h = mini ? 18 : 48;
  const gap = mini ? 1 : 2;
  const fit = Math.floor((h - (max - 1) * gap) / max);
  // Too many for a block each (under 2 px): the day is one column on the same scale, never a
  // stack cut off at the top
  const solid = fit < 2;
  const unit = solid ? (mini ? 5 : 8) : Math.min(mini ? 5 : 8, fit);
  const top = mini ? 0 : 16;
  const base = top + h;
  const height = base + (mini ? 1 : 18);
  const peak = m.days.findIndex((d) => d.shipped === m.max);
  const labelled = (i: number) => (picked !== null ? i === picked : m.days[i].today || (i === peak && m.max > (m.shippedToday ?? 0)));

  // What each day held at the last drawing: a block above that is new
  const before = useRef<Map<string, number> | null>(null);
  const was = before.current;
  useEffect(() => {
    before.current = new Map(m.days.flatMap((d) => (d.shipped === null ? [] : [[d.day, d.shipped] as const])));
  });

  return (
    <svg className="fp-sc-days" data-mini={mini || undefined} width={slot * m.days.length} height={height} aria-hidden="true" focusable="false" onPointerLeave={onHover && (() => onHover(null))}>
      <line className="fp-sc-base" x1="0" x2={slot * m.days.length} y1={base + 0.5} y2={base + 0.5} />
      {m.days.map((d, i) => {
        const x = i * slot + (slot - unit) / 2;
        const n = d.shipped ?? 0;
        const tall = solid ? (n ? Math.max(2, Math.round((n / max) * h)) : 0) : n * unit + Math.max(0, n - 1) * gap;
        const known = was?.get(d.day);
        return (
          <g key={d.day} className="fp-sc-day" data-today={d.today || undefined} data-picked={i === picked || undefined}
            onPointerEnter={onHover && (() => onHover(i))}
            onClick={onPin && (() => onPin(i))}
          >
            <rect className="fp-sc-hit" x={i * slot} y="0" width={slot} height={height} />
            {d.shipped === null && <line className="fp-sc-unknown" x1={x} x2={x + unit} y1={base - 3} y2={base - 3} />}
            {solid
              ? tall > 0 && <rect className="fp-sc-fill" x={x} y={base - gap - tall} width={unit} height={tall} />
              : Array.from({ length: n }, (_, k) => (
                  <rect key={k} className="fp-sc-fill" data-new={(known !== undefined && k >= known) || undefined} x={x} y={base - gap - (k + 1) * unit - k * gap} width={unit} height={unit} />
                ))}
            {!mini && d.shipped !== null && labelled(i) && (
              <text className="fp-sc-val" x={x + unit / 2} y={base - gap - tall - 5} textAnchor="middle">
                {d.shipped}
              </text>
            )}
            {!mini && (
              <text className="fp-sc-dayname" x={x + unit / 2} y={base + 14} textAnchor="middle">
                {d.label.slice(0, 1)}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

/**
 * The seven days as one stop: pointing at a day, or Left and Right on the focused chart, reads
 * that day out in the line above it; a screen reader gets the same seven days as a list.
 */
function Trend({ m, unread }: { m: StatusChartModel; unread: boolean }) {
  // A pointer reads a day while it is over it. A click, a tap or an arrow key pins a day: it
  // stays read after the pointer leaves (a finger leaves as soon as it taps) until it is
  // clicked again, Escape, or the chart loses focus
  const [pinned, setPicked] = useState<number | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  const picked = hover ?? pinned;
  const last = m.days.length - 1;
  const onKeyDown = (e: KeyboardEvent) => {
    const to: Record<string, number | null> = {
      ArrowLeft: pinned === null ? last : Math.max(0, pinned - 1),
      ArrowRight: pinned === null ? last : Math.min(last, pinned + 1),
      Home: 0,
      End: last,
      Escape: null,
    };
    if (!(e.key in to) || (e.key === "Escape" && pinned === null)) return;
    e.preventDefault();
    setHover(null);
    setPicked(to[e.key]);
  };
  const day = picked === null ? null : m.days[picked];
  const note = day
    ? // Short enough to stand where the week's total stood: the chart must not move under the pointer
      `${dayName(day)} · ${shown(day.shipped)}`
    : m.weekTotal === null
      ? unread
        ? "Couldn't read"
        : "Reading…"
      : `${m.weekTotal} in ${m.days.length} days`;
  return (
    <div className="fp-sc-trend" role="group" aria-label={`Shipped a day, the last ${m.days.length} days. Left and Right read each day.`} tabIndex={0} onKeyDown={onKeyDown} onBlur={() => setPicked(null)}>
      <p className="fp-sc-trend-head">
        <span className="fp-label">Shipped a day</span>
        <span className="fp-sc-note" aria-live="polite">
          {note}
        </span>
      </p>
      <Blocks m={m} picked={picked} onHover={setHover} onPin={(i) => setPicked(i === pinned ? null : i)} />
      <ol className="fp-visually-hidden">
        {m.days.map((d) => (
          <li key={d.day}>{dayWords(d)}</li>
        ))}
      </ol>
    </div>
  );
}

/* ---------------------------------------------------------------- the Floor's chart */

/** Memoised on its model: the Floor's clock ticks must not cut a dropping block short. */
export const StatusChart = memo(function StatusChart({ model: m, unread = false }: { model: StatusChartModel; /** The stats could not be read (not: are still being read). */ unread?: boolean }) {
  const rows = [
    { label: "Working", n: m.working.length, marks: workingMarks(m.working) },
    { label: "Needs you", n: m.needsYou, marks: repeat(m.needsYou, "waiting") },
    { label: "Shipped today", n: m.shippedToday, marks: repeat(m.shippedToday, "shipped") },
  ];
  return (
    <section className="fp-sc" data-status-chart="" aria-label="Status">
      <dl className="fp-sc-tally">
        {rows.map((r) => (
          <div key={r.label} className="fp-sc-row">
            <dt className="fp-label">{r.label}</dt>
            <dd>
              <span className="fp-sc-n">{shown(r.n)}</span>
              <Units marks={r.marks} cap={ROW_CAP} />
            </dd>
          </div>
        ))}
      </dl>
      <Trend m={m} unread={unread} />
    </section>
  );
});

/* ---------------------------------------------------------------- a repo lane's chart */

/**
 * A repo lane's own chart, in its header: the repo's marks (working, needs you, shipped today),
 * then its seven days on the scale every lane shares (`max`). One image with one name: it
 * stands inside the lane's heading.
 */
export function LaneStatusChart({ model: m, max }: { model: StatusChartModel; max: number }) {
  const said = chartSummary(m);
  return (
    <span className="fp-sc-lane" data-lane-chart="" role="img" aria-label={said} title={said}>
      <span className="fp-sc-lane-units">
        <Units marks={workingMarks(m.working)} cap={LANE_CAP} size={12} />
        <Units marks={repeat(m.needsYou, "waiting")} cap={LANE_CAP} size={12} />
        <Units marks={repeat(m.shippedToday, "shipped")} cap={LANE_CAP} size={12} />
      </span>
      <Blocks m={m} max={max} mini />
    </span>
  );
}
