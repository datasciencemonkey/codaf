import type { FloorStatsView, RepoFloorStats, RunView } from "../api/views";

/**
 * The status chart's numbers (#320). Pure.
 *
 * - **Now** is the Floor's own: the Working runs it draws (one mark each) and the Needs you
 *   count its section shows, so the chart and the sections under it are one read.
 * - **Shipped** (today, and a day over the last seven) is `GET /api/floor/stats`: the Floor's
 *   read holds only a page of Shipped. Until it is read it is unknown, never zero.
 */

export const CHART_DAYS = 7;

export interface ChartDay {
  /** YYYY-MM-DD on the owner's clock. */
  day: string;
  /** "Mon", "Tue", … in the owner's locale. */
  label: string;
  /** Pull requests shipped that day; null when the stats are not read. */
  shipped: number | null;
  today: boolean;
}

export interface StatusChartModel {
  /** Runs at work that need nothing from the owner, as the Floor lists them (the Working count). */
  working: RunView[];
  needsYou: number;
  /** Null until the stats are read. */
  shippedToday: number | null;
  /** Oldest day first; the last one is today. */
  days: ChartDay[];
  /** The tallest day (at least 1, so an empty week still has a scale). */
  max: number;
  /** Shipped over the seven days; null until the stats are read. */
  weekTotal: number | null;
}

const WEEKDAY = new Intl.DateTimeFormat(undefined, { weekday: "short" });
const pad = (n: number) => String(n).padStart(2, "0");
const ymd = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
/** A calendar day as local noon: no time zone or DST change moves it to another day. */
function dateOf(day: string): Date {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d, 12);
}

/** What the browser sends as `?utc_offset_minutes=`: minutes east of UTC. */
export const utcOffsetMinutes = (now: number = Date.now()) => -new Date(now).getTimezoneOffset();

type Counts = Pick<RepoFloorStats, "done_per_day">;

/** The seven days: the stats' own, or (unread) the owner's last seven with nothing known. */
function chartDays(counts: Counts | null, now: number): ChartDay[] {
  const days =
    counts && counts.done_per_day.length > 0
      ? counts.done_per_day.map((d) => ({ day: d.day, shipped: d.done as number | null }))
      : Array.from({ length: CHART_DAYS }, (_, i) => {
          const d = new Date(now);
          d.setHours(12, 0, 0, 0);
          d.setDate(d.getDate() - (CHART_DAYS - 1 - i));
          return { day: ymd(d), shipped: null };
        });
  return days.map((d, i) => ({ ...d, label: WEEKDAY.format(dateOf(d.day)), today: i === days.length - 1 }));
}

export function statusChart(input: {
  /** The Working list as the Floor draws it. */
  working: readonly RunView[];
  needsYou: number;
  /** `GET /api/floor/stats`; null while it is not read. */
  stats: FloorStatsView | null;
  now: number;
  /** One repo's lane; left out, the whole Floor. */
  repo?: string;
}): StatusChartModel {
  const { repo, stats } = input;
  const counts: Counts | null = repo === undefined ? stats : (stats?.repos.find((r) => r.repo === repo) ?? null);
  const days = chartDays(counts, input.now);
  const known = days.map((d) => d.shipped ?? 0);
  return {
    // A bay that needs the owner counts as needs you, not as working (#302)
    working: input.working.filter((r) => r.needs_you === null && (repo === undefined || r.repo === repo)),
    needsYou: input.needsYou,
    shippedToday: days[days.length - 1].shipped,
    days,
    max: Math.max(1, ...known),
    weekTotal: counts ? known.reduce((a, b) => a + b, 0) : null,
  };
}

/** The tallest day of any one repo: every lane's small chart is drawn on this one scale. */
export function laneScale(stats: FloorStatsView | null): number {
  return Math.max(1, ...(stats?.repos ?? []).flatMap((r) => r.done_per_day.map((d) => d.done)));
}

/** The seven days in words: what the drawing of them is called. */
export function daysSummary(m: StatusChartModel): string {
  const days = m.days.map((d) => `${d.today ? "today" : d.label} ${d.shipped ?? "not read yet"}`).join(", ");
  return `Shipped a day over the last ${m.days.length} days: ${days}.`;
}

/** The whole chart as one sentence, for where it is a single image (a lane header). */
export function chartSummary(m: StatusChartModel): string {
  const today = m.shippedToday === null ? "shipped today not read yet" : `${m.shippedToday} shipped today`;
  return `${m.working.length} working, ${m.needsYou} ${m.needsYou === 1 ? "needs" : "need"} you, ${today}. ${daysSummary(m)}`;
}
