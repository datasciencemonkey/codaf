import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";

// Floorplan S1 (#209), spec §2.3 and D1: people start many runs at once and watch one repo.
// Across two or more repos a repo bar appears: chips that filter the runs (never what needs the
// owner) and a Group control. Grouped by repo, each repo is a lane with its own small status chart (#320).

function renderFloor(api: FakeApi, hash = "#floor") {
  window.history.replaceState(null, "", hash);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

const settled = () => waitFor(() => expect(screen.getByTestId("next-line").textContent).not.toContain("Checking"));
const chips = () => screen.queryByRole("group", { name: "Show runs for" });
/** A lane's now, as its small chart (#320) is named: "1 working, 0 need you". */
const laneNow = (lane: HTMLElement) => lane.querySelector("[data-lane-chart]")?.getAttribute("aria-label")?.split(", ").slice(0, 2).join(", ");
const needsCount = () => screen.getByRole("region", { name: /^Needs you/ }).querySelector(".fp-count")?.textContent;

describe("Floor grouped and filtered by repo", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("shows the repo bar only across two or more repos; a chip filters the runs, never Needs you", async () => {
    const single = renderFloor(createFakeApi("runsInFlight"));
    await settled();
    expect(chips()).toBeNull();
    single.unmount();

    // A filter naming a repo that is not there hides every run: the bar stays, so All clears it
    const gone = renderFloor(createFakeApi("runsInFlight"), "#floor?repo=other%2Fgone");
    await settled();
    expect(screen.getByRole("region", { name: /^Shipped/ }).querySelector(".fp-count")?.textContent).toBe("0");
    fireEvent.click(within(chips()!).getByRole("button", { name: "All repos: 4 unfinished" }));
    expect(window.location.hash).toBe("#floor");
    gone.unmount();

    renderFloor(createFakeApi("multiRepo"));
    await settled();
    // Ordered by what needs the owner (each run that asks once, however many cards it has, and
    // a card with no run of its own: acme/share's is the proposal), then what is working; each
    // counts its unfinished runs once
    expect(within(chips()!).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "All repos: 6 unfinished",
      "acme/mcp-server: 3 unfinished, needs you",
      "acme/connector: 2 unfinished, needs you",
      "acme/share: 1 unfinished, needs you",
    ]);
    const before = needsCount();
    fireEvent.click(within(chips()!).getByRole("button", { name: /^acme\/share/ }));
    expect(window.location.hash).toBe("#floor?repo=acme%2Fshare");
    expect(within(chips()!).getByRole("button", { name: /^acme\/share/ }).getAttribute("aria-pressed")).toBe("true");
    const working = screen.getByRole("region", { name: /^Working/ });
    expect(within(working).getAllByRole("button", { name: /·/ }).map((b) => b.textContent)).toEqual(["acme/share · validate the share"]);
    expect(needsCount()).toBe(before);
  });

  it("groups into lanes in chip order with their own counts; an idle lane starts folded and pages its own history", async () => {
    const api = createFakeApi("prShipped");
    renderFloor(api);
    await settled();
    fireEvent.click(screen.getByRole("radio", { name: "Repo" }));
    expect(window.location.hash).toBe("#floor?group=repo");
    expect(window.localStorage.getItem("pf-floor-group")).toBe("repo");

    const lanes = [...document.querySelectorAll<HTMLElement>("[data-lane]")];
    expect(lanes.map((l) => [l.dataset.lane, laneNow(l)])).toEqual([
      ["acme/connector", "1 working, 0 need you"],
      ["acme/mcp-server", "0 working, 0 need you"],
    ]);
    // Inside a lane the repo is left out: what the run checks gets the room
    expect(within(lanes[0]).getByRole("button", { name: "SQL warehouse warm-up" })).toBeTruthy();
    const idle = within(lanes[1]).getByRole("button", { name: "acme/mcp-server" });
    expect(idle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(idle);
    expect(lanes[1].querySelectorAll(".fp-run:not(.fp-run-bay)")).toHaveLength(2);
    // The lane's first page of history fails: it can be asked for again
    api.fake.world.failures["GET /api/floor"] = { status: 503, body: { detail: "Not answering." } };
    await act(async () => fireEvent.click(within(lanes[1]).getByRole("button", { name: "Show all 6" })));
    expect(lanes[1].querySelectorAll(".fp-run:not(.fp-run-bay)")).toHaveLength(5);
    delete api.fake.world.failures["GET /api/floor"];
    await act(async () => fireEvent.click(within(lanes[1]).getByRole("button", { name: "Show older" })));
    await waitFor(() => expect(lanes[1].querySelectorAll(".fp-run:not(.fp-run-bay)")).toHaveLength(6));
  });

  it("after a restart, runs held for GitHub say why, offer Connect GitHub and count as needs you (#258, #302)", async () => {
    const held = renderFloor(createFakeApi("githubHeld"), "#floor?group=repo");
    await settled();
    expect(screen.getByTestId("next-line").textContent).toContain("Connect GitHub so runs can open pull requests.");
    const working = [...document.querySelectorAll<HTMLElement>("[data-lane] .fp-run-bay")];
    const why = "Connect GitHub so this run can start: every run ends in a pull request.";
    expect(working.map((b) => [b.querySelector(".fp-bay")?.textContent, b.querySelector(".fp-track-caption")?.textContent])).toEqual([
      ["Run 25", why],
      ["Run 23", "Working · 4 events"],
      ["Run 24", `2nd try · ${why}`],
      ["Run 26", "Working · 4 events"],
    ]);
    // The held runs stay bays (no card in Needs you), and each lane counts them as needs you.
    // A repo kept as its GitHub URL (live, #267) reads owner/name
    expect(screen.queryByRole("region", { name: /^Needs you/ })).toBeNull();
    expect([...document.querySelectorAll<HTMLElement>("[data-lane]")].map((l) => [l.querySelector(".fp-lane-name")?.textContent, laneNow(l)])).toEqual([
      ["acme/mcp-server", "1 working, 1 needs you"],
      ["acme/connector", "0 working, 1 needs you"],
      ["datasciencemonkey/partyfact-live-test", "1 working, 0 need you"],
    ]);
    expect(within(chips()!).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "All repos: 4 unfinished",
      "acme/mcp-server: 2 unfinished, needs you",
      "acme/connector: 1 unfinished, needs you",
      "datasciencemonkey/partyfact-live-test: 1 unfinished",
    ]);
    // The bay's own button does what the Next line's does: the code is on screen as Connections opens
    fireEvent.click(screen.getByRole("button", { name: "Connect GitHub: run 25" }));
    expect(await screen.findByRole("dialog", { name: "Connections" })).toBeTruthy();
    held.unmount();

    // GitHub not set up on this install: nothing to connect, so the line and the bays say why,
    // with no button. By status, the Working header counts what works and says how many need you
    renderFloor(createFakeApi("githubNotSetUp"));
    await settled();
    expect(screen.getByTestId("next-line").textContent).toBe("NextGitHub isn't set up on this install, so queued runs can't start.");
    const section = screen.getByRole("region", { name: /^Working/ });
    expect(within(section).getAllByText("GitHub isn't set up on this app, so this run can't start.")).toHaveLength(1);
    expect(within(section).queryByRole("button", { name: /^Connect GitHub/ })).toBeNull();
    expect(section.querySelector(".fp-section-head")?.textContent).toBe("Working2 need you2");
  });
});
