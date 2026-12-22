import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useApi } from "../api/context";
import type { RunsView, RunView } from "../api/types";
import type { ChartVariant } from "./floorRoute";
import { MarkShape, stateMarkOf, type MarkKind } from "./StateMark";
import { CHART_DAYS, chartSummary, dayStart, shippedAt, statusChart, type ChartDay, type StatusChartModel } from "./statusChartModel";
import "./statusChart.styles.css";

/**
 * The status chart (#320), as MOCK-UPS for the owner to pick from: three drawings of the same
 * numbers, chosen with `&chart=a|b|c` on a fake scenario. Throwaway: the one that is picked is
 * built properly (its own tests, hover and focus layer, table view, motion) and the rest go.
 *
 *   a  Title block: three figures in ruled cells, then seven columns.
 *   b  Tally: every run is its own state mark in a row; every pull request is a block on its day.
 *   c  Day line: the numbers as one sentence over a seven-day profile, drawn like a section.
 *
 * The same chart, smaller, stands in each repo lane's header.
 */

/* ---------------------------------------------------------------- the week's shipped runs */

/** How many older Shipped pages the mock reads to cover seven days. */
const MAX_PAGES = 12;

/**
 * Every shipped run of the last seven days, from the contract as it is: the Floor's read holds
 * the newest page of Shipped, and this pages back through `shipped_cursor` until it is past the
 * week. `knownSince` is how far back the reading reaches so far (null: the whole week).
 */
function useShippedWeek(view: RunsView | null, now: number): { shipped: RunView[]; knownSince: number | null } {
  const api = useApi();
  const since = dayStart(now, CHART_DAYS - 1);
  const first = useMemo(() => (view?.runs ?? []).filter((r) => r.pr !== null), [view]);
  const cursor = view?.shipped_cursor ?? null;
  const key = `${view?.shipped_total ?? -1}|${first[0]?.run_id ?? ""}|${since}`;
  const [older, setOlder] = useState<{ runs: RunView[]; done: boolean }>({ runs: [], done: false });
  const latest = useRef({ first, cursor });
  latest.current = { first, cursor };

  useEffect(() => {
    let cancelled = false;
    const reaches = (runs: readonly RunView[]) => runs.some((r) => (shippedAt(r) ?? Infinity) < since);
    const { first, cursor } = latest.current;
    if (cursor === null || reaches(first)) {
      setOlder((o) => ({ runs: o.runs, done: true }));
      return;
    }
    void (async () => {
      const runs: RunView[] = [];
      let next: string | null = cursor;
      for (let page = 0; next !== null && page < MAX_PAGES; page++) {
        const older: RunsView = await api.views.listRuns({ shippedCursor: next });
        if (cancelled) return;
        const shipped = older.runs.filter((r) => r.pr !== null);
        runs.push(...shipped);
        next = older.shipped_cursor;
        const done = next === null || reaches(shipped);
        setOlder({ runs: [...runs], done });
        if (done) return;
      }
    })().catch(() => {
      // Unread days stay unknown (dashed), never zero
    });
    return () => {
      cancelled = true;
    };
  }, [api, key, since]);

  const shipped = useMemo(() => [...first, ...older.runs], [first, older.runs]);
  const knownSince = older.done ? null : Math.min(now, ...shipped.map((r) => shippedAt(r) ?? Infinity));
  return { shipped, knownSince };
}

/* ---------------------------------------------------------------- the scope the lanes read */

interface ChartScope {
  variant: ChartVariant;
  shipped: RunView[];
  knownSince: number | null;
  now: number;
  /** The tallest day of any one repo: every lane draws on this one scale. */
  laneMax: number;
}

const Scope = createContext<ChartScope | null>(null);

export interface StatusChartMockProps {
  /** Which mock-up; undefined draws nothing and adds nothing. */
  variant: ChartVariant | undefined;
  view: RunsView | null;
  working: readonly RunView[];
  needsYou: number;
  now: number;
  /** Needs you and the runs: the lanes among them read the chart's scope. */
  children: ReactNode;
}

/** The chart at the top of the Floor, then the Floor itself (whose lanes carry the small one). */
export function StatusChartMock(props: StatusChartMockProps) {
  return props.variant ? <Charted {...props} variant={props.variant} /> : <>{props.children}</>;
}

function Charted({ variant, view, working, needsYou, now, children }: StatusChartMockProps & { variant: ChartVariant }) {
  const { shipped, knownSince } = useShippedWeek(view, now);
  const model = useMemo(() => statusChart({ working, needsYou, shipped, knownSince, now }), [working, needsYou, shipped, knownSince, now]);
  const laneMax = useMemo(
    () => Math.max(1, ...(view?.repos ?? []).map((r) => statusChart({ working: [], needsYou: 0, shipped, knownSince, now, repo: r.repo }).max)),
    [view?.repos, shipped, knownSince, now]
  );
  const scope = useMemo(() => ({ variant, shipped, knownSince, now, laneMax }), [variant, shipped, knownSince, now, laneMax]);
  return (
    <Scope.Provider value={scope}>
      {view !== null && (
        <section className="fp-sc" data-status-chart="" data-variant={variant} aria-label="Status">
          <p className="fp-visually-hidden">{chartSummary(model)}</p>
          {variant === "a" && <TitleBlock m={model} />}
          {variant === "b" && <Tally m={model} />}
          {variant === "c" && <DayLine m={model} />}
        </section>
      )}
      {children}
    </Scope.Provider>
  );
}

/* ---------------------------------------------------------------- shared marks */

const dayName = (d: ChartDay) => (d.today ? "Today" : d.label);
const dayTitle = (d: ChartDay) => `${dayName(d)}: ${d.shipped === null ? "not read yet" : `${d.shipped} shipped`}`;
const weekNote = (m: StatusChartModel) => (m.complete ? `${m.weekTotal} in ${CHART_DAYS} days` : "reading…");
/** The tallest known day, when it is not today (today is always labelled). */
const peakOf = (m: StatusChartModel) => {
  const i = m.days.findIndex((d) => d.shipped === m.max);
  return i >= 0 && !m.days[i].today && m.max > (m.days[m.days.length - 1].shipped ?? 0) ? i : -1;
};

/** A state mark at any size, off the Floor's own 16 px drawings (`StateMark.tsx`). */
function Unit({ mark, size = 16, agent, title }: { mark: MarkKind; size?: number; agent?: string; title?: string }) {
  return (
    <svg className="fp-sc-unit" data-mark={mark} data-agent={agent} viewBox="0 0 16 16" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
      {title && <title>{title}</title>}
      <MarkShape mark={mark} />
    </svg>
  );
}

/** A row of unit marks: at most `cap`, then how many more. */
function Units({ marks, cap, size }: { marks: { mark: MarkKind; agent?: string; title?: string }[]; cap: number; size?: number }) {
  const shown = marks.length > cap ? marks.slice(0, cap - 1) : marks;
  return (
    <span className="fp-sc-units">
      {shown.map((u, i) => (
        <Unit key={i} size={size} {...u} />
      ))}
      {marks.length > shown.length && <span className="fp-sc-more">{`+${marks.length - shown.length}`}</span>}
    </span>
  );
}

const workingUnits = (runs: readonly RunView[]) =>
  runs.map((r) => ({ mark: stateMarkOf(r.state).mark, agent: r.agent, title: `${r.repo}: ${stateMarkOf(r.state).word.toLowerCase()}` }));
const repeat = (n: number, mark: MarkKind) => Array.from({ length: n }, () => ({ mark }));

/* ---------------------------------------------------------------- the seven days, three ways */

interface DaysProps {
  m: StatusChartModel;
  /** The scale's top; the model's own unless the lanes share one. */
  max?: number;
  /** The small one in a lane header: no day letters, no values. */
  mini?: boolean;
}

/** Seven thin columns on one baseline; today in ink, the days before it in muted ink. */
function Columns({ m, max = m.max, mini = false }: DaysProps) {
  const slot = mini ? 7 : 24;
  const bar = mini ? 5 : 8;
  const h = mini ? 18 : 40;
  const top = mini ? 0 : 16;
  const base = top + h;
  const peak = peakOf(m);
  return (
    <svg className="fp-sc-days" data-mini={mini || undefined} width={slot * m.days.length} height={base + (mini ? 1 : 18)} role="img" aria-label={chartSummary(m)}>
      <line className="fp-sc-base" x1="0" x2={slot * m.days.length} y1={base + 0.5} y2={base + 0.5} />
      {m.days.map((d, i) => {
        const x = i * slot + (slot - bar) / 2;
        const tall = d.shipped ? Math.max(2, Math.round((d.shipped / max) * h)) : 0;
        return (
          <g key={d.start} className="fp-sc-day" data-today={d.today || undefined}>
            <title>{dayTitle(d)}</title>
            <rect className="fp-sc-hit" x={i * slot} y="0" width={slot} height={base + (mini ? 1 : 18)} />
            {d.shipped === null ? (
              <line className="fp-sc-unknown" x1={x} x2={x + bar} y1={base - 3} y2={base - 3} />
            ) : (
              tall > 0 && <rect className="fp-sc-fill" x={x} y={base - tall} width={bar} height={tall} />
            )}
            {!mini && d.shipped !== null && (d.today || i === peak) && (
              <text className="fp-sc-val" x={x + bar / 2} y={base - tall - 5} textAnchor="middle">
                {d.shipped}
              </text>
            )}
            {!mini && (
              <text className="fp-sc-dayname" x={x + bar / 2} y={base + 14} textAnchor="middle">
                {d.label.slice(0, 1)}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

/** Every pull request is one block, stacked on the day it shipped. */
function Blocks({ m, max = m.max, mini = false }: DaysProps) {
  const slot = mini ? 7 : 24;
  const h = mini ? 18 : 48;
  const gap = mini ? 1 : 2;
  // A block is 8 px (4 in a lane) until the tallest day no longer fits; then they all shrink
  const unit = Math.max(2, Math.min(mini ? 5 : 8, Math.floor((h - (max - 1) * gap) / max)));
  const top = mini ? 0 : 16;
  const base = top + h;
  const peak = peakOf(m);
  return (
    <svg className="fp-sc-days" data-mini={mini || undefined} width={slot * m.days.length} height={base + (mini ? 1 : 18)} role="img" aria-label={chartSummary(m)}>
      <line className="fp-sc-base" x1="0" x2={slot * m.days.length} y1={base + 0.5} y2={base + 0.5} />
      {m.days.map((d, i) => {
        const x = i * slot + (slot - unit) / 2;
        const n = d.shipped ?? 0;
        const tall = n * unit + Math.max(0, n - 1) * gap;
        return (
          <g key={d.start} className="fp-sc-day" data-today={d.today || undefined}>
            <title>{dayTitle(d)}</title>
            <rect className="fp-sc-hit" x={i * slot} y="0" width={slot} height={base + (mini ? 1 : 18)} />
            {d.shipped === null && <line className="fp-sc-unknown" x1={x} x2={x + unit} y1={base - 3} y2={base - 3} />}
            {Array.from({ length: n }, (_, k) => (
              <rect key={k} className="fp-sc-fill" x={x} y={base - gap - (k + 1) * unit - k * gap} width={unit} height={unit} />
            ))}
            {!mini && d.shipped !== null && (d.today || i === peak) && (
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

/** The stepped profile through the known days, on a `w` × `h` box; today's tread apart. */
function profile(m: StatusChartModel, max: number, w: number, h: number, pad: number) {
  const tread = w / m.days.length;
  const y = (n: number) => h - Math.round((n / max) * (h - pad));
  const from = m.days.findIndex((d) => d.shipped !== null);
  if (from < 0) return { line: "", area: "", today: "", from: m.days.length, tread, y };
  let line = "";
  m.days.forEach((d, i) => {
    if (i < from) return;
    const at = y(d.shipped ?? 0);
    line += i === from ? `M${i * tread} ${at}` : `V${at}`;
    line += `H${(i + 1) * tread}`;
  });
  const last = m.days.length - 1;
  return {
    line,
    area: `${line}V${h}H${from * tread}Z`,
    today: `M${last * tread} ${y(m.days[last].shipped ?? 0)}H${w}`,
    from,
    tread,
    y,
  };
}

/** The lane header's profile: 72 × 18, a dot where today ends. */
function MiniProfile({ m, max }: { m: StatusChartModel; max: number }) {
  const w = 72;
  const h = 18;
  const p = profile(m, max, w - 3, h - 1, 4);
  const end = p.y(m.shippedToday);
  return (
    <svg className="fp-sc-profile-mini" width={w} height={h + 1} role="img" aria-label={chartSummary(m)}>
      <title>{m.days.map(dayTitle).join(" · ")}</title>
      <line className="fp-sc-base" x1="0" x2={w} y1={h - 0.5} y2={h - 0.5} />
      {p.from > 0 && <line className="fp-sc-unknown" x1="0" x2={p.from * p.tread} y1={h - 4} y2={h - 4} />}
      <path className="fp-sc-step" d={p.line} />
      <path className="fp-sc-step-today" d={p.today} />
      <circle className="fp-sc-dot" cx={w - 3} cy={end} r="2.5" />
    </svg>
  );
}

/* ---------------------------------------------------------------- A: title block */

function TitleBlock({ m }: { m: StatusChartModel }) {
  const figs: { mark: MarkKind; label: string; n: number }[] = [
    { mark: "working", label: "Working", n: m.working.length },
    { mark: "waiting", label: "Needs you", n: m.needsYou },
    { mark: "shipped", label: "Shipped today", n: m.shippedToday },
  ];
  return (
    <>
      <dl className="fp-sc-figs">
        {figs.map((f) => (
          <div key={f.label} className="fp-sc-fig">
            <dt>
              <Unit mark={f.mark} size={12} />
              <span className="fp-label">{f.label}</span>
            </dt>
            <dd>{f.n}</dd>
          </div>
        ))}
      </dl>
      <div className="fp-sc-trend">
        <p className="fp-sc-trend-head">
          <span className="fp-label">Shipped a day</span>
          <span className="fp-sc-note">{weekNote(m)}</span>
        </p>
        <Columns m={m} />
      </div>
    </>
  );
}

/* ---------------------------------------------------------------- B: tally */

function Tally({ m }: { m: StatusChartModel }) {
  const rows = [
    { label: "Working", units: workingUnits(m.working) },
    { label: "Needs you", units: repeat(m.needsYou, "waiting") },
    { label: "Shipped today", units: repeat(m.shippedToday, "shipped") },
  ];
  return (
    <>
      <dl className="fp-sc-tally">
        {rows.map((r) => (
          <div key={r.label} className="fp-sc-tally-row">
            <dt className="fp-label">{r.label}</dt>
            <dd>
              <span className="fp-sc-n">{r.units.length}</span>
              <Units marks={r.units} cap={14} />
            </dd>
          </div>
        ))}
      </dl>
      <div className="fp-sc-trend">
        <p className="fp-sc-trend-head">
          <span className="fp-label">Shipped a day</span>
          <span className="fp-sc-note">{weekNote(m)}</span>
        </p>
        <Blocks m={m} />
      </div>
    </>
  );
}

/* ---------------------------------------------------------------- C: day line */

function DayLine({ m }: { m: StatusChartModel }) {
  // The drawing stretches to the column's width, so its strokes are non-scaling and everything
  // with a shape of its own (the dot, the words) is HTML laid over it
  const W = 700;
  const H = 44;
  const p = profile(m, m.max, W, H, 6);
  const peak = peakOf(m);
  const pct = (n: number) => `${(n / H) * 100}%`;
  return (
    <>
      <p className="fp-sc-line">
        <span>
          <b>{m.working.length}</b> working
        </span>
        <span>
          <b>{m.needsYou}</b> {m.needsYou === 1 ? "needs" : "need"} you
        </span>
        <span>
          <b>{m.shippedToday}</b> shipped today
        </span>
        <span className="fp-sc-note">{weekNote(m)}</span>
      </p>
      <div className="fp-sc-profile" role="img" aria-label={chartSummary(m)}>
        <div className="fp-sc-profile-plot">
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
            <path className="fp-sc-area" d={p.area} />
            {p.from > 0 && <line className="fp-sc-unknown" x1="0" x2={p.from * p.tread} y1={H - 6} y2={H - 6} />}
            <path className="fp-sc-step" d={p.line} />
            <path className="fp-sc-step-today" d={p.today} />
          </svg>
          {m.days.map(
            (d, i) =>
              d.shipped !== null &&
              (d.today || i === peak) && (
                <span key={d.start} className="fp-sc-profile-val" data-today={d.today || undefined} style={{ left: `${((i + 0.5) / m.days.length) * 100}%`, top: pct(p.y(d.shipped)) }}>
                  {d.shipped}
                </span>
              )
          )}
          <span className="fp-sc-profile-dot" style={{ top: pct(p.y(m.shippedToday)) }} />
        </div>
        <ol className="fp-sc-profile-days">
          {m.days.map((d) => (
            <li key={d.start} data-today={d.today || undefined} title={dayTitle(d)}>
              {dayName(d)}
            </li>
          ))}
        </ol>
      </div>
    </>
  );
}

/* ---------------------------------------------------------------- the lane header's chart */

/**
 * A repo lane's own chart (#320 mock-ups), in place of its counts line: the same drawing as the
 * one at the top of the Floor, smaller, for that repo alone. Null when no mock-up is on, so the
 * lane keeps its counts.
 */
export function useLaneChart(props: { repo: string; needsYou: number; working: readonly RunView[] }): ReactNode {
  return useContext(Scope) ? <LaneChart {...props} /> : null;
}

function LaneChart({ repo, needsYou, working }: { repo: string; needsYou: number; working: readonly RunView[] }) {
  const scope = useContext(Scope);
  const m = useMemo(
    () => (scope ? statusChart({ working, needsYou, shipped: scope.shipped, knownSince: scope.knownSince, now: scope.now, repo }) : null),
    [scope, working, needsYou, repo]
  );
  if (!scope || !m) return null;
  const said = chartSummary(m);
  return (
    <span className="fp-sc-lane" data-lane-chart="" data-variant={scope.variant} title={said}>
      <span className="fp-visually-hidden">{said}</span>
      {scope.variant === "a" && (
        <>
          <span className="fp-sc-lane-figs" aria-hidden="true">
            {(
              [
                ["working", m.working.length],
                ["waiting", m.needsYou],
                ["shipped", m.shippedToday],
              ] as const
            ).map(([mark, n]) => (
              <span key={mark} data-zero={n === 0 || undefined}>
                <Unit mark={mark} size={12} />
                {n}
              </span>
            ))}
          </span>
          <Columns m={m} max={scope.laneMax} mini />
        </>
      )}
      {scope.variant === "b" && (
        <>
          <span className="fp-sc-lane-units" aria-hidden="true">
            <Units marks={workingUnits(m.working)} cap={5} size={12} />
            <Units marks={repeat(m.needsYou, "waiting")} cap={5} size={12} />
            <Units marks={repeat(m.shippedToday, "shipped")} cap={5} size={12} />
          </span>
          <Blocks m={m} max={scope.laneMax} mini />
        </>
      )}
      {scope.variant === "c" && (
        <>
          <span className="fp-sc-lane-line" aria-hidden="true">
            {`${m.working.length} working · ${m.needsYou} ${m.needsYou === 1 ? "needs" : "need"} you · ${m.shippedToday} shipped today`}
          </span>
          <MiniProfile m={m} max={scope.laneMax} />
        </>
      )}
    </span>
  );
}
