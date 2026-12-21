import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FAKE_NOW, fakeRunView } from "../api/fake/runView.fake";
import { StationTrack } from "./StationTrack";

// Floorplan S1 (#209): the five stations, Queued → Sandbox → Working → Publishing → Shipped.
// Reached stations are filled, the current one carries the run's own state mark, and a tick
// travels the active segment only when a real new event arrives.

const stations = (container: HTMLElement) =>
  [...container.querySelectorAll("[data-station]")].map((s) => s.getAttribute("data-station"));

describe("StationTrack", () => {
  it("fills the stations reached, marks the current one, and says where the run is", () => {
    const { container, rerender } = render(<StationTrack run={fakeRunView({ event_count: 3 })} now={FAKE_NOW} />);
    expect(stations(container)).toEqual(["done", "done", "current", "todo", "todo"]);
    expect(container.querySelector("[data-station=current]")?.getAttribute("data-mark")).toBe("working");
    expect(screen.getByRole("img", { name: "Station 3 of 5: Working" })).toBeTruthy();
    expect(screen.getByText("Working · 3 events")).toBeTruthy();

    // A stopped run's track ends where it stopped: the stations after it will never come
    rerender(<StationTrack run={fakeRunView({ state: "failed", stage: "working" })} now={FAKE_NOW} labelled />);
    expect(stations(container)).toEqual(["done", "done", "current", "ended", "ended"]);
    expect(container.querySelector("[data-station=current]")?.getAttribute("data-mark")).toBe("stopped");
    // The focused bay names every station under the track
    expect(container.querySelector("svg")?.textContent).toBe("QueuedSandboxWorkingPublishingShipped");
  });

  it("sends one tick down the active segment when a new event arrives, never on first draw", () => {
    const { container, rerender } = render(<StationTrack run={fakeRunView({ event_count: 3 })} now={FAKE_NOW} />);
    expect(container.querySelectorAll(".fp-track-tick")).toHaveLength(0);
    rerender(<StationTrack run={fakeRunView({ event_count: 4 })} now={FAKE_NOW} />);
    expect(container.querySelectorAll(".fp-track-tick")).toHaveLength(1);
    // A finished run has no active segment, so nothing travels
    rerender(<StationTrack run={fakeRunView({ event_count: 5, state: "in_review", stage: "shipped" })} now={FAKE_NOW} />);
    expect(container.querySelectorAll(".fp-track-tick")).toHaveLength(0);
  });
});
