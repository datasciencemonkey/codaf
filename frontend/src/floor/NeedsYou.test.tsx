import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";

// Floorplan S4 (#212, spec §2.3, §2.8): Needs you on the Floor. The decisions come first, oldest
// first, then stopped runs, then flagged content to review; a decided card collapses to its
// one-line receipt, which the view carries for 24 h (#220), so it survives a reload.

function renderFloor(api: FakeApi) {
  window.history.replaceState(null, "", "#floor");
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

const needsYou = () => screen.getByRole("region", { name: /Needs you/ });
const titles = () => within(needsYou()).getAllByRole("heading", { level: 3 }).map((h) => h.textContent);

describe("NeedsYou", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("puts every decision first, then the stopped run, then the flagged content to review", async () => {
    renderFloor(createFakeApi("needsApproval"));
    await waitFor(() => expect(titles()).toHaveLength(7));
    expect(within(needsYou()).getByRole("heading", { level: 2 }).textContent).toContain("7");
    expect(titles().slice(0, 5).sort()).toEqual([
      "Allow this change?",
      "Allow this command?",
      "Allow this command?",
      "Start this run?",
      "The agent asks:",
    ]);
    expect(titles().slice(5)).toEqual(["Run stopped", "Review flagged content"]);
  });

  it("collapses an answered question to its receipt, which holds while the server still lists it", async () => {
    const api = createFakeApi("needsApproval");
    renderFloor(api);
    await waitFor(() => expect(titles()).toHaveLength(7));
    const question = within(needsYou()).getByRole("article", { name: "The agent asks:" });
    const field = within(question).getByRole("textbox", { name: "Your answer" });
    fireEvent.change(field, { target: { value: "read:catalog" } });
    field.focus();
    await act(async () => {
      fireEvent.click(within(question).getByRole("button", { name: "Send" }));
    });

    const receipt = await within(needsYou()).findByText("Answered");
    const row = receipt.closest("li")!;
    expect(row.textContent).toMatch(/^Run 06read:catalogAnswered\d\d:\d\d$/);
    expect(document.activeElement).toBe(row);
    expect(within(needsYou()).getAllByRole("status").map((s) => s.textContent)).toContain("Answered: read:catalog");
    // The run waits for the worker to resume it, so the server still lists the question
    expect(api.fake.world.attention.some((i) => i.kind === "awaiting_input" && !i.approvals)).toBe(true);
    expect(within(needsYou()).queryByRole("article", { name: "The agent asks:" })).toBeNull();
    expect(screen.getByTestId("next-line").textContent).toContain("6 runs are waiting for you.");
  });

  it("keeps a decision's receipt across a reload, and collapses a card decided in another tab", async () => {
    // Approved four minutes ago (the view's decided list): a reload still shows its receipt
    const api = createFakeApi("needsApproval");
    // Loaded inside act, so React has also run the effects that follow the cards. Waiting for the
    // cards alone can return before `useLiveRefresh` listens for focus, and the focus below is lost
    await act(async () => void renderFloor(api));
    expect(titles()).toHaveLength(7);
    const approved = within(needsYou()).getByText("Approved").closest("li")!;
    expect(approved.textContent).toMatch(/^—recipient token refresh \(agent-written text\)Approved\d\d:\d\d$/);

    // Allowed elsewhere: the next read turns its card into the receipt, and says so
    const write = api.fake.world.attention.find((i) => i.kind === "mcp_write_approval")!;
    expect((await api.attention.approveMcpWrite(write.approval_id!, write.args_sha256!, write.mcp_service!, api.fake.world.csrf)).ok).toBe(true);
    await act(async () => void window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(within(needsYou()).queryByRole("article", { name: "Allow this change?" })).toBeNull());
    expect(within(needsYou()).getByText("Allowed").closest("li")!.textContent).toMatch(/^—genie_create_space \(agent-written text\)Allowed\d\d:\d\d$/);
    expect(within(needsYou()).getAllByRole("status").map((s) => s.textContent)).toContain("Allowed: genie_create_space");
  });

  it("shows newer flags on a run whose flags this tab dismissed as a card again, not under the old receipt", async () => {
    const api = createFakeApi("needsApproval");
    renderFloor(api);
    await waitFor(() => expect(titles()).toHaveLength(7));
    const flag = within(needsYou()).getByRole("article", { name: "Review flagged content" });
    const item = api.fake.world.attention.find((i) => i.kind === "injection")!;
    await act(async () => void fireEvent.click(within(flag).getByRole("button", { name: "Dismiss" })));
    await within(needsYou()).findByText("Dismissed");

    // The run's results are recorded again with new flags: the same `flag:<run_id>`, a new event
    const w = api.fake.world;
    w.flagEvents[item.run_id!] = 4300;
    w.attention.push({ ...item, created_at: new Date(w.now).toISOString() });
    await act(async () => void window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(within(needsYou()).getByRole("article", { name: "Review flagged content" })).toBeTruthy());
    expect(within(needsYou()).queryByText("Dismissed")).toBeNull();
    expect(screen.getByTestId("next-line").textContent).toContain("7 runs are waiting for you.");
  });
});
