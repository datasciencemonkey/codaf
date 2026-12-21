import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FAKE_NOW, fakeRunView } from "../api/fake/runView.fake";
import { RunBay } from "./RunBay";

// Floorplan S1 (#209), spec §2.3: a run on the Floor is a numbered bay. At rest it shows its
// number, its status glyph, what it checks, its live station track, its links and one action; focused
// (`#floor/run/<id>`) it expands in place into the run's detail with its live activity.

const HOSTS = ["github.com", "partner.cloud.databricks.com"];

function bay(props: Partial<Parameters<typeof RunBay>[0]> = {}) {
  const handlers = { onFocus: vi.fn(), onCancel: vi.fn(), onRetry: vi.fn() };
  const api = createFakeApi("runsInFlight", { now: FAKE_NOW });
  const view = render(
    <ApiProvider api={api}>
      <ul>
        <RunBay run={fakeRunView({ run_id: "run_08conn" })} now={FAKE_NOW} allowedHosts={HOSTS} focused={false} showRepo {...handlers} {...props} />
      </ul>
    </ApiProvider>
  );
  return { ...view, ...handlers };
}

describe("RunBay", () => {
  it("shows the bay's number, what it checks, its track, links and Cancel, and opens on click or Enter", () => {
    const { container, onFocus, onCancel } = bay();
    const row = container.querySelector("li")!;
    expect(row.querySelector(".fp-bay")?.textContent).toBe("Run 08");
    // Really working: its status glyph is the conveyor (#293)
    expect(row.querySelector(".fp-row-glyph svg.fp-belt")).toBeTruthy();
    const open = screen.getByRole("button", { name: "acme/connector · check the User-Agent" });
    expect(open.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByRole("img", { name: "Station 3 of 5: Working" })).toBeTruthy();
    expect(within(row).getByText("Working · 3 events")).toBeTruthy();
    expect(within(row).getByText("Sandbox running")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Cancel run 08" }));
    expect(onCancel).toHaveBeenCalledWith(expect.objectContaining({ run_id: "run_08conn" }));
    expect(onFocus).not.toHaveBeenCalled();

    // The whole row is a target for a pointer; the button is the target for a keyboard
    fireEvent.click(row.querySelector(".fp-track")!);
    fireEvent.click(open);
    expect(onFocus.mock.calls).toEqual([["run_08conn"], ["run_08conn"]]);
  });

  it("drops the repo inside its lane, shows hidden characters, and offers Try again once it stopped", () => {
    // What a run checks is agent-written: a character that would reorder it shows as its code point
    const stopped = fakeRunView({ run_id: "run_03", seq: 3, intent: "check the\u202e User-Agent", state: "failed", stage: "working", can_cancel: false, can_retry: true });
    const { onRetry } = bay({ run: stopped, showRepo: false });
    expect(screen.getByRole("button", { name: "check the U+202E User-Agent" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Cancel/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again: run 03" }));
    expect(onRetry).toHaveBeenCalledWith(stopped);
  });

  it("expands in place when focused: how long, the Cell, every station, the live activity and the links", async () => {
    const { onFocus } = bay({ focused: true });
    const open = screen.getByRole("button", { name: "acme/connector · check the User-Agent" });
    expect(open.getAttribute("aria-expanded")).toBe("true");
    const detail = screen.getByRole("region", { name: "Run 08" });
    expect(document.activeElement).toBe(detail);
    expect(screen.getByText("Working · 4m")).toBeTruthy();
    expect(detail.querySelector(".fp-detail-meta")?.textContent).toBe("Connected ISV · Claude Code · run_08conn");
    expect(within(detail).getByRole("img", { name: "Claude Code run at Working." })).toBeTruthy();
    expect(within(detail).getByRole("img", { name: "Station 3 of 5: Working" }).textContent).toBe(
      "QueuedSandboxWorkingPublishingShipped"
    );
    expect(within(detail).getByText("Guardrails: nothing blocked or flagged")).toBeTruthy();
    expect(within(detail).getByText("Sandbox pf-run-08 · running")).toBeTruthy();
    expect(within(detail).getByText("No Omni session")).toBeTruthy();
    await act(async () => {});
    expect(within(detail).getByRole("log", { name: "Activity" }).querySelectorAll("li")).toHaveLength(3);

    fireEvent.click(screen.getByRole("button", { name: "Close run 08" }));
    expect(onFocus).toHaveBeenCalledWith(null);
  });

  it("an open bay lists the attempts it retried, each opening its own run (#293)", () => {
    const first = fakeRunView({ run_id: "run_06", seq: 6, state: "failed", stage: "working", can_cancel: false, ended_at: new Date(FAKE_NOW - 3_600_000).toISOString() });
    const { onFocus } = bay({ focused: true, run: fakeRunView({ run_id: "run_08conn", attempt: 2, parent_run_id: "run_06" }), earlier: [first] });
    const detail = screen.getByRole("region", { name: "Run 08" });
    const attempt = within(detail).getByRole("button", { name: "Open run 06: Stopped at Working, 1h ago" });
    expect(attempt.textContent).toBe("06Stopped at Working1h ago");
    fireEvent.click(attempt);
    expect(onFocus).toHaveBeenCalledWith("run_06");
  });
});
