import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { ARCHIVE_SANDBOX_STILL_UP } from "../api/fake/scenarios.fake";
import { FloorShell } from "./FloorShell";

// #266: a finished run is archived from its bay with its whole attempt chain; the Archive page
// (`#floor/archive`) lists the archived chains, pages back, restores one and deletes one with
// the hold-to-confirm button. Every refusal is the backend's own plain words.

function renderFloor(api: FakeApi, hash = "#floor?fake=archive") {
  window.history.replaceState(null, "", hash);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

const settled = () => waitFor(() => expect(screen.getByTestId("next-line").textContent).not.toContain("Checking"));
const archivePage = () => screen.findByRole("region", { name: /^Archive/ });

describe("Archive", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("archives a finished run from its bay, and says why when the chain is not finished", async () => {
    const api = createFakeApi("archive");
    renderFloor(api, "#floor/run/run_21conn");
    await settled();
    const shipped = screen.getByRole("region", { name: /^Shipped/ });
    expect(within(shipped).getByRole("link", { name: "Archive · 11" }).getAttribute("href")).toBe("#floor/archive");

    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Archive run 21" })));
    await waitFor(() => expect(screen.getByText("Run 21 is in the Archive.")).toBeTruthy());
    expect(window.location.hash).toBe("#floor");
    expect(document.querySelector('[data-run-id="run_21conn"]')).toBeNull();
    expect(within(shipped).getByRole("link", { name: "Archive · 12" })).toBeTruthy();

    // A failed attempt whose retry still runs: its chain cannot go yet, so no Archive is offered
    window.location.hash = "#floor/run/run_22conn1";
    const detail = await screen.findByRole("region", { name: "Run 22" });
    expect(within(detail).queryByRole("button", { name: /^Archive/ })).toBeNull();
    // A refusal is the backend's own words
    api.fake.world.failures["POST /api/runs/run_12conn/archive"] = {
      status: 409,
      body: { detail: "Attempt 2 of this run is still going. Cancel it first." },
    };
    window.location.hash = "#floor/run/run_12conn";
    await act(async () => fireEvent.click(await screen.findByRole("button", { name: "Archive run 12" })));
    await waitFor(() => expect(screen.getByText("Attempt 2 of this run is still going. Cancel it first.")).toBeTruthy());
  });

  it("lists the archived chains, pages back, restores one and deletes one with a hold", async () => {
    const api = createFakeApi("archive");
    renderFloor(api);
    await settled();
    fireEvent.click(screen.getByRole("link", { name: "Archive · 11" }));
    const page = await archivePage();
    expect(window.location.hash).toBe("#floor/archive?fake=archive");
    expect(screen.queryByRole("region", { name: /^Working/ })).toBeNull();
    // The two attempts of run 20 are one row; a page of ten runs, then the older one
    await waitFor(() => expect(within(page).getAllByRole("listitem")).toHaveLength(9));
    const chain = within(page).getByRole("listitem", { name: "Run 20" });
    expect(within(chain).getByText("Stopped · 2 attempts")).toBeTruthy();
    await act(async () => fireEvent.click(within(page).getByRole("button", { name: "Show older" })));
    await waitFor(() => expect(within(page).getAllByRole("listitem")).toHaveLength(10));
    expect(within(page).queryByRole("button", { name: "Show older" })).toBeNull();

    await act(async () => fireEvent.click(within(chain).getByRole("button", { name: "Restore run 20" })));
    await waitFor(() => expect(screen.getByText("Run 20 and its other attempt are back on the Floor.")).toBeTruthy());
    expect(within(page).queryByRole("listitem", { name: "Run 20" })).toBeNull();
    await waitFor(() => expect(page.querySelector(".fp-section-head .fp-count")?.textContent).toBe("9"));

    // Delete says what it removes and what stays, then asks for the hold (or its two steps)
    const run04 = within(page).getByRole("listitem", { name: "Run 04" });
    fireEvent.click(within(run04).getByRole("button", { name: "Delete run 04" }));
    expect(
      within(run04).getByText(
        "Deletes this run and its history from PartyFact. The pull request on GitHub and the Omni transcript stay."
      )
    ).toBeTruthy();
    const hold = within(run04).getByRole("button", { name: "Hold to delete" });
    fireEvent.click(hold, { detail: 1 });
    await act(async () => fireEvent.click(within(run04).getByRole("button", { name: "Confirm delete" }), { detail: 1 }));
    await waitFor(() => expect(screen.getByText("Run 04 and its history are deleted.")).toBeTruthy());
    expect(api.fake.requests).toContain("DELETE /api/runs/run_04conn");
    expect(within(page).queryByRole("listitem", { name: "Run 04" })).toBeNull();

    // The backend refuses while the run's Sandbox is not deleted yet, in plain words
    const run03 = within(page).getByRole("listitem", { name: "Run 03" });
    fireEvent.click(within(run03).getByRole("button", { name: "Delete run 03" }));
    fireEvent.click(within(run03).getByRole("button", { name: "Hold to delete" }), { detail: 1 });
    await act(async () => fireEvent.click(within(run03).getByRole("button", { name: "Confirm delete" }), { detail: 1 }));
    // On the row it is about: the page can be long
    await waitFor(() =>
      expect(within(run03).getByRole("alert").textContent).toMatch(/^This run's Sandbox isn't deleted yet\. The worker deletes it/)
    );
    expect(api.fake.requests).toContain(`DELETE /api/runs/${ARCHIVE_SANDBOX_STILL_UP}`);
    expect(within(page).getByRole("listitem", { name: "Run 03" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Back to the Floor" }));
    expect(window.location.hash).toBe("#floor?fake=archive");
    await waitFor(() => expect(screen.getByRole("region", { name: /^Working/ })).toBeTruthy());
    // Run 20's chain is back (its stop waits in Needs you); one run fewer is archived for good
    expect(screen.getByRole("link", { name: "Archive · 8" })).toBeTruthy();
  });

  it("archives the whole attempt chain as one unit, and says so", async () => {
    const api = createFakeApi("archive");
    for (const run of api.fake.world.runs) if (run.issue_number === 20) run.archived_at = null;
    renderFloor(api, "#floor/run/run_20mcp2");
    await settled();
    const detail = await screen.findByRole("region", { name: "Run 20" });
    const button = within(detail).getByRole("button", { name: "Archive run 20 and its other attempt" });
    expect(button.textContent).toBe("Archive all 2 attempts");

    await act(async () => fireEvent.click(button));
    await waitFor(() => expect(screen.getByText("Run 20 and its other attempt are in the Archive.")).toBeTruthy());
    expect(api.fake.world.runs.filter((r) => r.issue_number === 20).every((r) => r.archived_at)).toBe(true);
    // The Archive link has focus: the row it was on is gone
    await waitFor(() => expect(document.activeElement?.textContent).toBe("Archive · 11"));
  });

  it("takes a run archived from an older Shipped page off the Floor", async () => {
    const api = createFakeApi("prShipped");
    renderFloor(api, "#floor");
    await settled();
    const shipped = screen.getByRole("region", { name: /^Shipped/ });
    await act(async () => fireEvent.click(within(shipped).getByRole("button", { name: "Show all 12" })));
    await waitFor(() => expect(shipped.querySelectorAll(".fp-run:not(.fp-run-bay)")).toHaveLength(12));
    window.location.hash = "#floor/run/run_01mcp";
    await act(async () => fireEvent.click(await screen.findByRole("button", { name: "Archive run 01" })));

    await waitFor(() => expect(shipped.querySelectorAll(".fp-run:not(.fp-run-bay)")).toHaveLength(11));
    expect(shipped.querySelector('[data-run-id="run_01mcp"]')).toBeNull();
  });

  it("says an archived run opened by its id is in the Archive, with the way there", async () => {
    renderFloor(createFakeApi("archive"), "#floor/run/run_05mcp");
    await settled();
    expect(await screen.findByText("Run 05 is in the Archive.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the Archive" }).getAttribute("href")).toBe("#floor/archive");
    expect(screen.queryByRole("region", { name: "Run 05" })).toBeNull();
  });

  it("names every attempt a chain's delete removes", async () => {
    const api = createFakeApi("archive");
    renderFloor(api, "#floor/archive");
    const page = await archivePage();
    const chain = await within(page).findByRole("listitem", { name: "Run 20" });
    fireEvent.click(within(chain).getByRole("button", { name: "Delete run 20" }));
    const copy =
      "Deletes this run's 2 attempts and their history from PartyFact. The pull request on GitHub and the Omni transcript stay.";
    expect(within(chain).getByText(copy)).toBeTruthy();
    // A screen reader hears it at the hold
    const hold = within(chain).getByRole("button", { name: "Hold to delete" });
    expect(document.getElementById(hold.getAttribute("aria-describedby") ?? "")?.textContent).toBe(copy);
    fireEvent.click(hold, { detail: 1 });
    await act(async () => fireEvent.click(within(chain).getByRole("button", { name: "Confirm delete" }), { detail: 1 }));
    await waitFor(() => expect(screen.getByText("Run 20 and its other attempt are deleted.")).toBeTruthy());
    expect(api.fake.world.runs.some((r) => r.issue_number === 20)).toBe(false);
  });

  it("says when the archive could not be read, and reads it again", async () => {
    const api = createFakeApi("archive");
    api.fake.world.failures["GET /api/floor/archive"] = { status: 503, body: { detail: "The run store is not answering." } };
    renderFloor(api, "#floor/archive");
    const page = await archivePage();
    expect((await within(page).findByRole("alert")).textContent).toContain("The run store is not answering.");
    delete api.fake.world.failures["GET /api/floor/archive"];
    await act(async () => fireEvent.click(within(page).getByRole("button", { name: "Try again" })));
    await waitFor(() => expect(within(page).getAllByRole("listitem")).toHaveLength(9));
  });

  it("opens from the command palette, says when nothing is archived, and the brand still goes Home", async () => {
    const { container } = renderFloor(createFakeApi("runsInFlight"), "#floor");
    await settled();
    expect(screen.queryByRole("link", { name: /^Archive ·/ })).toBeNull();
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    fireEvent.click(await screen.findByRole("option", { name: /Archive$/ }));
    const page = await archivePage();
    expect(window.location.hash).toBe("#floor/archive");
    expect(await within(page).findByText("Nothing is archived. Finished runs you archive wait here.")).toBeTruthy();
    const bar = container.querySelector("header.fp-bar") as HTMLElement;
    expect(within(bar).getByRole("link", { name: "PartyFact" }).getAttribute("href")).toBe("#home");
  });
});
