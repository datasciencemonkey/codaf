import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FAKE_NOW } from "../api/fake/runView.fake";
import type { UpdateSummary } from "../api/types";
import { updatesOf } from "./chatModel";
import { UpdateSummaries } from "./UpdateSummaries";

// #319 (design 2026-12-22 goal 7): at the top of the run's console, one summary per update to the
// PR, the newest on top and open, the older ones folded. Done and You are the worker's words;
// Matters is the app's, and an update with nothing in it says "Nothing risky."

const at = (minutesAgo: number) => new Date(FAKE_NOW - minutesAgo * 60_000).toISOString();
const newest: UpdateSummary = {
  at: at(3),
  done: "Added retries to the Genie client. 3 files changed, tests pass.",
  you: "Set GENIE_RETRIES before merging.",
  matters: [
    { kind: "dependency", text: "Updates a dependency (httpx 0.27 -> 0.28)" },
    { kind: "migration", text: "Adds migration 191" },
  ],
};
const older: UpdateSummary = { at: at(25), done: "Retries 429s with backoff.", you: null, matters: [] };

describe("UpdateSummaries", () => {
  it("shows the newest update's Done, You and Matters on top, folds the older ones, and says Nothing risky.", () => {
    // A push the run stream brought since the read goes on top; one already read is not repeated
    const live: UpdateSummary = { at: at(1), done: null, you: null, matters: [] };
    const updates = updatesOf([newest, older], [live, newest]);
    expect(updates.map((u) => u.at)).toEqual([live.at, newest.at, older.at]);

    render(<UpdateSummaries updates={updates.slice(1)} now={FAKE_NOW} />);
    const card = screen.getByRole("region", { name: "What each update did" });
    const top = card.querySelector<HTMLElement>("[data-newest]")!;
    expect(within(top).getByText("Latest update")).toBeTruthy();
    expect([...top.querySelectorAll("dt")].map((d) => d.textContent)).toEqual(["Done", "You", "Matters"]);
    expect(within(top).getByText("Set GENIE_RETRIES before merging.")).toBeTruthy();
    // Shape and word: each matter's kind is said, its text is the app's
    expect([...top.querySelectorAll(".fp-summary-matters li")].map((li) => li.textContent)).toEqual([
      "Dependency: Updates a dependency (httpx 0.27 -> 0.28)",
      "Migration: Adds migration 191",
    ]);

    const folded = card.querySelector<HTMLDetailsElement>("details")!;
    expect(folded.open).toBe(false);
    expect(within(folded).getByText("Retries 429s with backoff.", { selector: ".fp-summary-gist" })).toBeTruthy();
    fireEvent.click(folded.querySelector("summary")!);
    expect(folded.open).toBe(true);
    expect(within(folded).getByText("Nothing.")).toBeTruthy();
    expect(within(folded).getByText("Nothing risky.")).toBeTruthy();
    // Folded or open, the worker's words are marked as theirs (AGENTS.md invariant 9)
    expect(within(folded).getByText("Done and You are agent-written text")).toBeTruthy();
    // Before the first update (or while the backend reports none) there is no card
    const { container } = render(<UpdateSummaries updates={updatesOf(null)} now={FAKE_NOW} />);
    expect(container.innerHTML).toBe("");
  });
});
