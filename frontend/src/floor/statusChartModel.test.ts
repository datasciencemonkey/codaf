import { describe, expect, it } from "vitest";
import { createFakeApi } from "../api/fake";
import type { RunView } from "../api/types";
import { chartDays, dayStart, statusChart } from "./statusChartModel";

// #320 mock-ups: the chart's numbers are counted from the runs the Floor reads, never typed in
const NOW = new Date(2026, 11, 22, 15, 0, 0).getTime();

async function everyShipped(): Promise<RunView[]> {
  const api = createFakeApi("statusWeek", { now: NOW });
  const shipped: RunView[] = [];
  let cursor: string | undefined;
  do {
    const view = await api.views.listRuns({ shippedCursor: cursor });
    shipped.push(...view.runs.filter((r) => r.pr !== null));
    cursor = view.shipped_cursor ?? undefined;
  } while (cursor);
  return shipped;
}

describe("the status chart's numbers (#320)", () => {
  it("counts the pull requests shipped on each of the last seven local days, today last, for every repo or one", async () => {
    const shipped = await everyShipped();
    expect(chartDays(shipped, NOW, null).map((d) => d.shipped)).toEqual([2, 4, 1, 3, 5, 2, 3]);
    expect(chartDays(shipped, NOW, null, "acme/share").map((d) => d.shipped)).toEqual([0, 1, 0, 1, 1, 1, 0]);
    const model = statusChart({ working: [], needsYou: 0, shipped, knownSince: null, now: NOW });
    expect([model.shippedToday, model.max, model.weekTotal, model.complete]).toEqual([3, 5, 20, true]);
  });

  it("leaves a day the Floor has not read back to as unknown, never zero", async () => {
    const days = chartDays(await everyShipped(), NOW, dayStart(NOW, 2));
    expect(days.map((d) => d.shipped)).toEqual([null, null, null, null, 5, 2, 3]);
    // Today itself unread: "shipped today" is unknown too, not 0
    expect(statusChart({ working: [], needsYou: 0, shipped: [], knownSince: NOW, now: NOW }).shippedToday).toBeNull();
  });
});
