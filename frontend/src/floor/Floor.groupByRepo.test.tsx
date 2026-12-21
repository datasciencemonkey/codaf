import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";

// Floorplan S1 (#209), spec §2.3 and D1: people start many runs at once and watch one repo.
// Across two or more repos a repo bar appears: chips that filter the runs (never what needs the
// owner) and a Group control. Grouped by repo, each repo is a lane with its own counts.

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
    // Ordered by what needs the owner (its cards and stopped runs in Needs you: acme/share's is
    // the proposal), then what is working; each counts its unfinished runs once
    expect(within(chips()!).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "All repos: 6 unfinished",
      "acme/connector: 2 unfinished, needs you",
      "acme/mcp-server: 3 unfinished, needs you",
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
    expect(lanes.map((l) => [l.dataset.lane, l.querySelector(".fp-lane-counts")?.textContent])).toEqual([
      ["acme/connector", "needs you 0 · working 1 · shipped 6"],
      ["acme/mcp-server", "needs you 0 · working 0 · shipped 6"],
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

  it("after a restart, runs held for GitHub are queued bays that say so, counted under Working (#258, #260)", async () => {
    const held = renderFloor(createFakeApi("githubHeld"), "#floor?group=repo");
    await settled();
    expect(screen.getByTestId("next-line").textContent).toContain("Connect GitHub so runs can open pull requests.");
    const working = [...document.querySelectorAll<HTMLElement>("[data-lane] .fp-run-bay")];
    expect(working.map((b) => [b.querySelector(".fp-bay")?.textContent, b.querySelector(".fp-track-caption")?.textContent])).toEqual([
      ["Run 25", "Waiting for GitHub. Connect it to start."],
      ["Run 23", "Working · 4 events"],
      ["Run 26", "Working · 4 events"],
      ["Run 24", "Waiting for GitHub · 2nd try. Connect it to start."],
    ]);
    // Nothing is in Needs you: no repo carries the waiting ring, and the tried-again first
    // attempt (needs_human) is history in its lane, not a bay "Waiting for you"
    expect(screen.queryByRole("region", { name: /^Needs you/ })).toBeNull();
    // A repo kept as its GitHub URL (live, #267) reads owner/name
    expect([...document.querySelectorAll<HTMLElement>("[data-lane]")].map((l) => [l.querySelector(".fp-lane-name")?.textContent, l.querySelector(".fp-lane-counts")?.textContent])).toEqual([
      ["acme/mcp-server", "needs you 0 · working 2 · shipped 2"],
      ["datasciencemonkey/partyfact-live-test", "needs you 0 · working 1 · shipped 0"],
      ["acme/connector", "needs you 0 · working 1 · shipped 0"],
    ]);
    expect(within(chips()!).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "All repos: 4 unfinished",
      "acme/mcp-server: 2 unfinished",
      "datasciencemonkey/partyfact-live-test: 1 unfinished",
      "acme/connector: 1 unfinished",
    ]);
    held.unmount();

    // GitHub not set up on this install: nothing to connect, so the line and the bays say why
    renderFloor(createFakeApi("githubNotSetUp"));
    await settled();
    expect(screen.getByTestId("next-line").textContent).toBe("NextGitHub isn't set up on this install, so queued runs can't start.");
    expect(within(screen.getByRole("region", { name: /^Working/ })).getAllByText("Waiting for GitHub. It isn't set up on this install.")).toHaveLength(1);
  });
});
