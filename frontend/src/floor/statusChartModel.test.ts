import { describe, expect, it } from "vitest";
import type { FloorStatsView } from "../api/views";
import { fakeRunView } from "../api/fake/runView.fake";
import { chartSummary, laneScale, statusChart } from "./statusChartModel";

const NOW = new Date(2026, 11, 22, 15, 0, 0).getTime();
/** A December 2026 day's short name in the runner's own locale: "Sun" in English. */
const wd = (dayOfMonth: number) => new Intl.DateTimeFormat(undefined, { weekday: "short" }).format(new Date(2026, 11, dayOfMonth, 12));
const LABELS = [16, 17, 18, 19, 20, 21, 22].map(wd);
const week = (done: number[]) => done.map((n, i) => ({ day: `2026-12-${16 + i}`, done: n }));
const STATS: FloorStatsView = {
  in_work: 9,
  needs_you: 9,
  done_today: 3,
  done_per_day: week([2, 4, 1, 3, 5, 2, 3]),
  as_of: new Date(NOW).toISOString(),
  utc_offset_minutes: 0,
  repos: [
    { repo: "acme/connector", in_work: 9, needs_you: 9, done_today: 2, done_per_day: week([1, 2, 0, 2, 3, 1, 2]) },
    { repo: "acme/share", in_work: 9, needs_you: 9, done_today: 0, done_per_day: week([0, 1, 0, 1, 1, 1, 0]) },
  ],
};
const working = [
  fakeRunView({ run_id: "a", repo: "acme/connector", state: "running" }),
  fakeRunView({ run_id: "b", repo: "acme/share", state: "queued" }),
  // Drawn under Working, but it waits on the owner: needs you, not working (#302)
  fakeRunView({ run_id: "c", repo: "acme/share", state: "queued", needs_you: { reason: "sign_in", approval_ids: [] } }),
];

describe("the status chart's numbers (#320)", () => {
  it("draws the Floor's own working runs and needs-you count, and shipped a day from the stats, today last", () => {
    const m = statusChart({ working, needsYou: 4, stats: STATS, now: NOW });
    expect(m.working.map((r) => r.run_id)).toEqual(["a", "b"]);
    expect([m.needsYou, m.shippedToday, m.max, m.weekTotal]).toEqual([4, 3, 5, 20]);
    expect(m.days.map((d) => [d.day, d.label, d.shipped, d.today])).toEqual(
      [2, 4, 1, 3, 5, 2, 3].map((n, i) => [`2026-12-${16 + i}`, LABELS[i], n, i === 6])
    );
    const [wed, thu, fri, sat, sun, mon] = LABELS;
    expect(chartSummary(m)).toBe(
      `2 working, 4 need you, 3 shipped today. Shipped a day over the last 7 days: ${wed} 2, ${thu} 4, ${fri} 1, ${sat} 3, ${sun} 5, ${mon} 2, today 3.`
    );

    // A lane: its repo's own days, on the scale every lane shares
    const lane = statusChart({ working, needsYou: 1, stats: STATS, now: NOW, repo: "acme/share" });
    expect([lane.working.map((r) => r.run_id), lane.shippedToday, lane.days.map((d) => d.shipped)]).toEqual([["b"], 0, [0, 1, 0, 1, 1, 1, 0]]);
    expect(laneScale(STATS)).toBe(3);
  });

  it("leaves what it has not read as unknown, never zero: no stats yet, or a repo the stats do not name", () => {
    for (const m of [
      statusChart({ working, needsYou: 4, stats: null, now: NOW }),
      statusChart({ working, needsYou: 0, stats: STATS, now: NOW, repo: "acme/new" }),
    ]) {
      expect([m.shippedToday, m.weekTotal, m.days.map((d) => d.shipped)]).toEqual([null, null, [null, null, null, null, null, null, null]]);
      // The days still stand on the owner's own calendar
      expect(m.days.map((d) => d.label)).toEqual(LABELS);
      expect(chartSummary(m)).toContain("shipped today not read yet");
    }
  });
});
