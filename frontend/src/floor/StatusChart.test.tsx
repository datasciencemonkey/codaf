import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { fakeRunView } from "../api/fake/runView.fake";
import { FloorShell } from "./FloorShell";
import { StatusChart } from "./StatusChart";
import { statusChart } from "./statusChartModel";

// #320: the status chart at the top of the Floor and, smaller, in each repo lane's header.
// Every run at work is its own state mark; every pull request is a block on the day it shipped.

const NOW = new Date(2026, 11, 22, 15, 0, 0).getTime();
/** A December 2026 day's short name in the runner's own locale: "Sun" in English. */
const wd = (dayOfMonth: number) => new Intl.DateTimeFormat(undefined, { weekday: "short" }).format(new Date(2026, 11, dayOfMonth, 12));
const chart = () => screen.getByRole("region", { name: "Status" });
const row = (label: string) => {
  const dt = within(chart()).getByText(label);
  const dd = dt.nextElementSibling as HTMLElement;
  return [dd.querySelector(".fp-sc-n")?.textContent, [...dd.querySelectorAll<SVGElement>(".fp-sc-unit")].map((u) => u.dataset.mark).join(" ")];
};
const blocks = (root: ParentNode) => [...root.querySelectorAll<SVGGElement>(".fp-sc-day")].map((d) => d.querySelectorAll(".fp-sc-fill").length);
const note = () => chart().querySelector(".fp-sc-note")?.textContent;

describe("StatusChart", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("stands above Needs you with the Floor's own numbers, and in each lane header for that repo alone", async () => {
    window.history.replaceState(null, "", "#floor?group=repo");
    render(
      <ApiProvider api={createFakeApi("statusWeek", { now: NOW })}>
        <FloorShell />
      </ApiProvider>
    );
    await waitFor(() => expect(note()).toBe("20 in 7 days"));

    // One mark per working run in its own state; the counts are the sections' own
    expect(row("Working")).toEqual(["6", "working publishing working working queued working"]);
    expect(row("Needs you")).toEqual([screen.getByRole("region", { name: /^Needs you/ }).querySelector(".fp-count")?.textContent, Array(7).fill("waiting").join(" ")]);
    expect(row("Shipped today")).toEqual(["3", "shipped shipped shipped"]);
    expect(blocks(chart())).toEqual([2, 4, 1, 3, 5, 2, 3]);
    expect(chart().compareDocumentPosition(screen.getByRole("region", { name: /^Needs you/ })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const lanes = [...document.querySelectorAll<HTMLElement>("[data-lane]")].map((l) => {
      const small = within(l).getByRole("img", { name: /working/ });
      return [l.dataset.lane, small.getAttribute("aria-label")?.split(". ")[0], blocks(small)];
    });
    expect(lanes).toEqual([
      ["acme/mcp-server", "2 working, 2 need you, 1 shipped today", [1, 1, 1, 0, 1, 0, 1]],
      ["acme/connector", "2 working, 2 need you, 2 shipped today", [1, 2, 0, 2, 3, 1, 2]],
      ["acme/share", "2 working, 1 needs you, 0 shipped today", [0, 1, 0, 1, 1, 1, 0]],
    ]);
  });

  it("counts a run held for a sign-in or GitHub as needs you, though it has no card in Needs you", async () => {
    // GitHub is disconnected: two queued runs are held (bays under Working, no card), two work
    window.history.replaceState(null, "", "#floor");
    render(
      <ApiProvider api={createFakeApi("githubHeld", { now: NOW })}>
        <FloorShell />
      </ApiProvider>
    );
    await waitFor(() => expect(note()).toMatch(/ in 7 days$/));
    expect(screen.queryByRole("region", { name: /^Needs you/ })).toBeNull();
    expect([row("Working"), row("Needs you")]).toEqual([
      ["2", "working working"],
      ["2", "waiting waiting"],
    ]);
  });

  it("reads each day out with the arrow keys or a tap, and goes back to the week's total", () => {
    const stats = createFakeApi("statusWeek", { now: NOW }).views.getFloorStats({ utcOffsetMinutes: 0 - new Date(NOW).getTimezoneOffset() });
    return stats.then((s) => {
      render(<StatusChart model={statusChart({ working: [fakeRunView()], needsYou: 0, stats: s, now: NOW })} />);
      const days = screen.getByRole("group", { name: /^Shipped a day/ });
      expect(note()).toBe("20 in 7 days");
      fireEvent.keyDown(days, { key: "ArrowLeft" });
      expect(note()).toBe("Today · 3");
      fireEvent.keyDown(days, { key: "ArrowLeft" });
      fireEvent.keyDown(days, { key: "ArrowLeft" });
      expect(note()).toBe(`${wd(20)} · 5`);
      fireEvent.keyDown(days, { key: "Escape" });
      expect(note()).toBe("20 in 7 days");
      // A tap (a click) reads a day out and it stays read; a second tap puts the total back
      const thursday = days.querySelectorAll(".fp-sc-day")[1];
      fireEvent.pointerEnter(thursday);
      fireEvent.click(thursday);
      fireEvent.pointerLeave(days.querySelector("svg")!);
      expect(note()).toBe(`${wd(17)} · 4`);
      fireEvent.click(thursday);
      expect(note()).toBe("20 in 7 days");
      // The same seven days as words, for a screen reader
      expect(within(days).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
        `${wd(16)}: 2 shipped`,
        `${wd(17)}: 4 shipped`,
        `${wd(18)}: 1 shipped`,
        `${wd(19)}: 3 shipped`,
        `${wd(20)}: 5 shipped`,
        `${wd(21)}: 2 shipped`,
        "Today: 3 shipped",
      ]);
    });
  });

  it("draws what it could not read as unknown, never as zero, and says so", () => {
    const model = statusChart({ working: [fakeRunView()], needsYou: 2, stats: null, now: NOW });
    const { rerender } = render(<StatusChart model={model} />);
    expect(row("Shipped today")).toEqual(["–", ""]);
    expect(blocks(chart())).toEqual([0, 0, 0, 0, 0, 0, 0]);
    expect(chart().querySelectorAll(".fp-sc-unknown")).toHaveLength(7);
    expect(note()).toBe("Reading…");
    rerender(<StatusChart model={model} unread />);
    expect(note()).toBe("Couldn't read");
    expect(within(chart()).getAllByRole("listitem")[6].textContent).toBe("Today: not read");
  });
});
