import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";
import { clockTime } from "./runsModel";

// #317 (design 2026-12-22 goal 6): "Message the worker", next to the worker on a working run and
// an open chat. The text goes to that run's own Omni session; the bubble shows it sent, then
// delivered, and the worker's latest reply, clipped, with "More in Omni". Disabled with the
// backend's reason while the worker can't take one. On the `chatOpen` fake.

const NOW = Date.parse("2026-12-21T14:00:00Z");

function renderFloor(api: FakeApi, hash = "#floor") {
  window.history.replaceState(null, "", hash);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

const settled = () => waitFor(() => expect(screen.getByTestId("next-line").textContent).not.toContain("Checking"));
const row = (runId: string) => document.querySelector<HTMLElement>(`li[data-run-id="${runId}"]`)!;

describe("Message the worker (#317)", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("sends from the open bay: sent, then delivered, then the worker's reply with More in Omni and the push it made; an MCP-sent message says so (#346)", async () => {
    const api = createFakeApi("chatOpen", { now: NOW });
    renderFloor(api, "#floor/run/run_44conn");
    await settled();
    const bubble = screen.getByRole("group", { name: "Message the worker, run 44" });
    // On a reload it shows the newest message and the worker's latest reply, from the view
    expect(within(bubble).getByText("Add a test for the 503 path too, and read the retry count from GENIE_RETRIES.")).toBeTruthy();
    // That one came in through /mcp (#346): an MCP client's words, under the tag that says so;
    // the owner's own from the bubble below says nothing
    expect(bubble.querySelector(".fp-bubble-sent .fp-bubble-foot")?.textContent).toBe("Agent-written textvia MCP · Claude Code");
    expect(within(bubble).getByRole("link", { name: "More in Omni (opens in a new tab)" }).getAttribute("href")).toBe(
      "https://partner.cloud.databricks.com/omnigent/c/sess_44?o=7474"
    );

    const field = within(bubble).getByRole("textbox", { name: "Message the worker" });
    fireEvent.change(field, { target: { value: "Also log each retry." } });
    await act(async () => fireEvent.keyDown(field, { key: "Enter" }));
    expect(api.fake.requests).toContain("POST /api/runs/run_44conn/messages");
    expect((field as HTMLTextAreaElement).value).toBe("");
    const at = clockTime(new Date(NOW).toISOString());
    expect(within(bubble).getByText("Also log each retry.")).toBeTruthy();
    expect(within(bubble).getByRole("status").textContent).toBe(`Sent ${at}`);
    expect(bubble.querySelector(".fp-via")).toBeNull();

    // The worker takes it (the run stream's worker_message), then replies and pushes
    await act(async () => api.fake.advance(2_000));
    expect(within(bubble).getByRole("status").textContent).toBe(`Delivered · sent ${at}`);
    await act(async () => api.fake.advance(8_000));
    expect(within(bubble).getByText("Done. I changed 1 file and the tests pass.")).toBeTruthy();
    const feed = screen.getByRole("log", { name: "Activity" });
    expect(within(feed).getByText("PR #44 · Did what you asked. 1 file changed, tests pass.")).toBeTruthy();
    const summary = screen.getByRole("region", { name: "What each update did" });
    expect(summary.querySelector(".fp-summary-card[data-newest]")?.textContent).toContain("Did what you asked. 1 file changed, tests pass.");
  });

  it("opens under a row and folds with Escape; says why it is off, and why a send was refused, keeping the text", async () => {
    const api = createFakeApi("chatOpen", { now: NOW });
    renderFloor(api);
    await settled();
    // Still starting: the bubble is there, its field off, with the backend's reason
    fireEvent.click(within(row("run_47conn")).getByRole("button", { name: "Message the worker: run 47" }));
    const starting = screen.getByRole("group", { name: "Message the worker, run 47" });
    expect((within(starting).getByRole("textbox", { name: "Message the worker" }) as HTMLTextAreaElement).disabled).toBe(true);
    expect(within(starting).getByText("The worker is still starting.")).toBeTruthy();

    // A working run's worker takes messages; the field has the cursor as the bubble opens
    const toggle = within(row("run_46shar")).getByRole("button", { name: "Message the worker: run 46" });
    fireEvent.click(toggle);
    const bubble = screen.getByRole("group", { name: "Message the worker, run 46" });
    const field = within(bubble).getByRole("textbox", { name: "Message the worker" });
    expect(document.activeElement).toBe(field);
    api.fake.world.failures["POST /api/runs/run_46shar/messages"] = { status: 409, body: { detail: "Messages to the worker aren't available yet." } };
    fireEvent.change(field, { target: { value: "Check the docs build too." } });
    await act(async () => fireEvent.click(within(bubble).getByRole("button", { name: "Send to the worker of run 46" })));
    await waitFor(() => expect(within(bubble).getByRole("status").textContent).toBe("Not sent: Messages to the worker aren't available yet."));
    expect((field as HTMLTextAreaElement).value).toBe("Check the docs build too.");

    // Escape never throws a draft away; with the field empty it folds the bubble
    fireEvent.keyDown(field, { key: "Escape" });
    expect(screen.getByRole("group", { name: "Message the worker, run 46" })).toBeTruthy();
    fireEvent.change(field, { target: { value: "" } });
    fireEvent.keyDown(field, { key: "Escape" });
    expect(screen.queryByRole("group", { name: "Message the worker, run 46" })).toBeNull();
    expect(document.activeElement).toBe(toggle);
    // A run whose chat is closed has no bubble
    expect(within(row("run_42mcp")).queryByRole("button", { name: /^Message the worker/ })).toBeNull();
  });
});
