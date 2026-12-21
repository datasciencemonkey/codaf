import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";

// Floorplan S1 (#209), spec §2.3: the runs surface on the Floor. Working runs are numbered bays
// with live station tracks; Shipped is the ledger (the history, paged); a bay focuses in place
// through `#floor/run/<id>`; Cancel and Try again are the legacy writes; a live region says
// when a run ships, stops or is cancelled.

function renderFloor(api: FakeApi, hash = "#floor") {
  window.history.replaceState(null, "", hash);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

const region = (name: RegExp) => screen.getByRole("region", { name });
const settled = () => waitFor(() => expect(screen.getByTestId("next-line").textContent).not.toContain("Checking"));

describe("Floor runs surface", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("lays out working bays with live tracks, and Shipped as the ledger, five first and then the rest", async () => {
    const api = createFakeApi("prShipped");
    renderFloor(api);
    await settled();
    const working = region(/^Working/);
    expect(within(working).getByRole("button", { name: "acme/connector · SQL warehouse warm-up" })).toBeTruthy();
    expect(within(working).getByText("Publishing")).toBeTruthy();

    const shipped = region(/^Shipped/);
    expect(shipped.querySelector(".fp-section-head .fp-count")?.textContent).toBe("12");
    expect(shipped.querySelectorAll(".fp-run:not(.fp-run-bay)")).toHaveLength(5);
    // The first page held ten; "Show all" pages in the rest from the contract's cursor
    await act(async () => fireEvent.click(within(shipped).getByRole("button", { name: "Show all 12" })));
    await waitFor(() => expect(shipped.querySelectorAll(".fp-run:not(.fp-run-bay)")).toHaveLength(12));
    expect(api.fake.requests.filter((r) => r === "GET /api/floor").length).toBeGreaterThan(1);
    expect(within(shipped).getByRole("button", { name: "Show fewer" })).toBeTruthy();

    // A run that only arrived with that page opens once, in place, with one stream
    const older = shipped.querySelectorAll<HTMLElement>(".fp-run:not(.fp-run-bay)")[11];
    fireEvent.click(within(older).getByRole("button", { name: /·/ }));
    await act(async () => {});
    expect(document.querySelectorAll(`[data-run-id="${older.dataset.runId}"]`)).toHaveLength(1);
    expect(document.querySelectorAll(".fp-detail")).toHaveLength(1);
    expect(api.fake.requests.filter((r) => r === `STREAM /api/floor/runs/${older.dataset.runId}/stream`)).toHaveLength(1);
  });

  it("says the runs couldn't be read, never that there are none, and Try again reads them (#269)", async () => {
    const api = createFakeApi("errors");
    renderFloor(api);
    const working = await screen.findByRole("region", { name: /^Working/ });
    await waitFor(() => expect(working.textContent).toContain("Couldn't read the runs."));
    const shipped = region(/^Shipped/);
    expect(shipped.textContent).toContain("Couldn't read the runs.");
    expect(document.body.textContent).not.toMatch(/Nothing is running|Pull requests land here/);
    // Unread is not none: no count while an empty list can't be read
    expect(working.querySelector(".fp-count")?.textContent).toBe("–");
    expect(shipped.querySelector(".fp-count")?.textContent).toBe("–");

    delete api.fake.world.failures["GET /api/floor"];
    await act(async () => fireEvent.click(within(working).getByRole("button", { name: "Try again" })));
    await waitFor(() => expect(within(working).getByRole("button", { name: "acme/connector · check the User-Agent" })).toBeTruthy());
    expect(working.textContent).not.toContain("Couldn't read the runs.");
  });

  it("focuses a bay in place through the hash; Escape closes it; a deep link opens it", async () => {
    const api = createFakeApi("runsInFlight");
    const { unmount } = renderFloor(api);
    await settled();
    fireEvent.click(within(region(/^Working/)).getByRole("button", { name: "acme/connector · check the User-Agent" }));
    expect(window.location.hash).toBe("#floor/run/run_08conn");
    const detail = screen.getByRole("region", { name: "Run 08" });
    await waitFor(() => expect(within(detail).getByRole("log", { name: "Activity" }).querySelectorAll("li").length).toBe(3));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(window.location.hash).toBe("#floor");
    expect(screen.queryByRole("region", { name: "Run 08" })).toBeNull();
    unmount();

    renderFloor(createFakeApi("runsInFlight"), "#floor/run/run_07conn");
    await settled();
    expect(screen.getByRole("region", { name: "Run 07" })).toBeTruthy();
  });

  it("cancels a working run and says so; a run outside the sections still opens, and Try again queues it", async () => {
    const api = createFakeApi("needsApproval");
    const inFlight = createFakeApi("runsInFlight");
    const { unmount } = renderFloor(inFlight);
    await settled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel run 10" }));
    await waitFor(() => expect(screen.getByText("Run 10 was cancelled.")).toBeTruthy());
    // A failure with no words of its own is said plainly, never as an HTTP status
    inFlight.fake.world.failures["POST /api/runs/run_09conn/cancel"] = { status: 500, body: {} };
    fireEvent.click(screen.getByRole("button", { name: "Cancel run 09" }));
    await waitFor(() => expect(screen.getByText("Couldn't cancel run 09. Try again.")).toBeTruthy());
    const stopped = screen.getByText("Stopped").closest("details")!;
    expect(within(stopped).getByRole("button", { name: "acme/connector · pagination on list endpoints" })).toBeTruthy();
    unmount();

    // Run 03 stopped and waits in Needs you; its own link still opens its bay, and says so when
    // it cannot be read, until the next refresh reads it
    api.fake.world.failures["GET /api/floor/runs/run_03mcp"] = { status: 503, body: { detail: "Not answering." } };
    renderFloor(api, "#floor/run/run_03mcp");
    await screen.findByText("Couldn't load that run.");
    delete api.fake.world.failures["GET /api/floor/runs/run_03mcp"];
    fireEvent.focus(window);
    const detail = await screen.findByRole("region", { name: "Run 03" });
    expect(within(detail).getByText("pytest failed: 2 tests in test_oauth.py")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Try again: run 03" })));
    await waitFor(() => expect(screen.getByText("Run 03 is queued to try again.")).toBeTruthy());
    expect(api.fake.requests).toContain("POST /api/runs/run_03mcp/retry");
  });

  it("draws a retried run's attempts as one bay: the first try is inside it, opens alone, and closes back to it (#293)", async () => {
    renderFloor(createFakeApi("everySection"));
    await settled();
    // Run 19 failed and was tried again as run 20: one bay under Working, nothing of it under Stopped
    const working = region(/^Working/);
    expect(within(working).getByText("Working · 3 events · 2nd try")).toBeTruthy();
    expect(document.querySelectorAll('[data-run-id="run_19conn1"]')).toHaveLength(0);
    expect(document.querySelector(".fp-stopped .fp-count")?.textContent).toBe("1");

    fireEvent.click(within(working).getByRole("button", { name: "acme/connector · error codes" }));
    fireEvent.click(within(screen.getByRole("region", { name: "Run 20" })).getByRole("button", { name: /^Open run 19 Stopped at Working/ }));
    expect(window.location.hash).toBe("#floor/run/run_19conn1");
    // The earlier try is in the view already: it opens at once, with no read of its own
    expect(screen.getByRole("region", { name: "Run 19" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close run 19" }));
    expect(window.location.hash).toBe("#floor/run/run_19conn2");
    expect(screen.getByRole("region", { name: "Run 20" })).toBeTruthy();
  });
});
