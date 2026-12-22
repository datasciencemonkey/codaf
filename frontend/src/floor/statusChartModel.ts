import type { RunView } from "../api/types";

/**
 * The status chart's numbers (#320 mock-ups): now (working, needs you, shipped today) and the
 * pull requests shipped on each of the last seven days. Pure. Every number is counted from the
 * runs the Floor has read; nothing here is made up.
 */

export const CHART_DAYS = 7;

export interface ChartDay {
  /** Local midnight that opens the day, epoch ms. */
  start: number;
  /** "Mon", "Tue", … in the owner's locale. */
  label: string;
  /** Pull requests shipped that day; null when the Floor has not read that far back yet. */
  shipped: number | null;
  today: boolean;
}

export interface StatusChartModel {
  /** Runs at work that need nothing from the owner, newest first (the Working count). */
  working: RunView[];
  needsYou: number;
  /** Null when the Floor has not read today's shipped runs to the end yet. */
  shippedToday: number | null;
  /** Oldest day first; the last one is today. */
  days: ChartDay[];
  /** The tallest day (at least 1, so an empty week still has a scale). */
  max: number;
  /** Shipped over the days that are known. */
  weekTotal: number;
  /** Every day is known. */
  complete: boolean;
}

/** Local midnight `back` days before the day `now` is in (DST-safe: by calendar day). */
export function dayStart(now: number, back = 0): number {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - back);
  return d.getTime();
}

/**
 * When a run shipped: the end of its attempt (the PR is opened as the run ends), else its last
 * event. Null for a run that has not shipped.
 */
export function shippedAt(run: RunView): number | null {
  if (run.pr === null) return null;
  const at = Date.parse(run.ended_at ?? run.last_event_at ?? "");
  return Number.isNaN(at) ? null : at;
}

const WEEKDAY = new Intl.DateTimeFormat(undefined, { weekday: "short" });

/**
 * The last seven local days. `shipped` holds every shipped run read so far; `knownSince` is how
 * far back that reading is complete (null: all of it), so an unread day is unknown, never zero.
 */
export function chartDays(shipped: readonly RunView[], now: number, knownSince: number | null, repo?: string): ChartDay[] {
  const starts = Array.from({ length: CHART_DAYS }, (_, i) => dayStart(now, CHART_DAYS - 1 - i));
  const counts = starts.map(() => 0);
  const seen = new Set<string>();
  for (const run of shipped) {
    if (seen.has(run.run_id) || (repo !== undefined && run.repo !== repo)) continue;
    seen.add(run.run_id);
    const at = shippedAt(run);
    if (at === null || at < starts[0] || at > now) continue;
    // The last day whose start is not after it
    let i = starts.length - 1;
    while (i > 0 && starts[i] > at) i--;
    counts[i]++;
  }
  return starts.map((start, i) => ({
    start,
    label: WEEKDAY.format(start),
    shipped: knownSince !== null && start < knownSince ? null : counts[i],
    today: i === starts.length - 1,
  }));
}

export function statusChart(input: {
  /** The Working list as the Floor draws it. */
  working: readonly RunView[];
  needsYou: number;
  shipped: readonly RunView[];
  knownSince: number | null;
  now: number;
  repo?: string;
}): StatusChartModel {
  const days = chartDays(input.shipped, input.now, input.knownSince, input.repo);
  const known = days.map((d) => d.shipped ?? 0);
  return {
    // A bay that needs the owner counts as needs you, not as working (#302)
    working: input.working.filter((r) => r.needs_you === null && (input.repo === undefined || r.repo === input.repo)),
    needsYou: input.needsYou,
    shippedToday: days[days.length - 1].shipped,
    days,
    max: Math.max(1, ...known),
    weekTotal: known.reduce((a, b) => a + b, 0),
    complete: days.every((d) => d.shipped !== null),
  };
}

/** The seven days in words: what the drawing of them is called. */
export function daysSummary(m: StatusChartModel): string {
  const days = m.days.map((d) => `${d.today ? "today" : d.label} ${d.shipped ?? "not read yet"}`).join(", ");
  return `Shipped a day over the last ${CHART_DAYS} days: ${days}.`;
}

/** The whole chart as one sentence, for where it is a single image (a lane header). */
export function chartSummary(m: StatusChartModel): string {
  const today = m.shippedToday === null ? "shipped today not read yet" : `${m.shippedToday} shipped today`;
  return `${m.working.length} working, ${m.needsYou} ${m.needsYou === 1 ? "needs" : "need"} you, ${today}. ${daysSummary(m)}`;
}
