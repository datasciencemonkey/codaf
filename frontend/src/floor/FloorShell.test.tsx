import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorRoot } from "./FloorRoot";
import { FloorShell } from "./FloorShell";

// Floorplan S0 (#201): the shell renders on the in-memory fakes, reads only the contract's views
// through the state hooks, keeps Lava on the one next action, and routes its overlays through
// the hash.

function renderFloor(api: FakeApi, hash = "#floor") {
  window.history.replaceState(null, "", hash);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

const nextLine = () => screen.getByTestId("next-line");

describe("FloorShell", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("draws the top bar, the Next line and the sections, with one Lava action", async () => {
    const { container } = renderFloor(createFakeApi("needsApproval"));
    // Six pending approvals plus one stopped run
    await waitFor(() => expect(nextLine().textContent).toContain("7 runs are waiting for you."));

    const bar = container.querySelector("header.fp-bar") as HTMLElement;
    // The app's one screen names itself: heading navigation starts at the product (#249)
    expect(within(bar).getByRole("heading", { level: 1, name: "PartyFact" })).toBeTruthy();
    expect(
      within(bar).getByRole("button", { name: "Connections: Databricks background sign-in on, GitHub connected" })
    ).toBeTruthy();
    expect(within(bar).getByRole("button", { name: "Command palette" })).toBeTruthy();
    expect(within(bar).getByRole("button", { name: /Agent/ })).toBeTruthy();

    const needs = screen.getByRole("region", { name: /Needs you/ });
    // The approvable command and the one that can never be allowed (cards: NeedsYou.test.tsx)
    expect(within(needs).getAllByText("Allow this command?")).toHaveLength(2);
    expect(within(needs).getByText("git push --force origin main")).toBeTruthy();
    expect(within(needs).getByText("Run stopped")).toBeTruthy();
    expect(screen.getByRole("region", { name: /Working/ }).querySelectorAll(".fp-row")).toHaveLength(2);
    expect(within(screen.getByRole("region", { name: /Shipped/ })).getByText("PR #39")).toBeTruthy();
    // Lava is a fill on exactly one control: the next action
    expect(container.querySelectorAll(".fp-next-action")).toHaveLength(1);

    fireEvent.click(screen.getByTestId("theme-toggle"));
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("opens Connections and the Agent sheet through the hash; Escape closes them", async () => {
    const api = createFakeApi("runsInFlight");
    renderFloor(api);
    await waitFor(() => expect(nextLine().textContent).toContain("runs working"));

    fireEvent.click(screen.getByRole("button", { name: /^Connections:/ }));
    expect(window.location.hash).toBe("#floor/connections");
    const connections = screen.getByRole("dialog", { name: "Connections" });
    expect(within(connections).getByText("you@partner.com")).toBeTruthy();
    expect(within(connections).getByRole("region", { name: "GitHub" }).textContent).toContain("Connected as partner-dev");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(window.location.hash).toBe("#floor");
    expect(screen.queryByRole("dialog")).toBeNull();

    // The top bar's Agent control (the agent panel has its own "Agent settings")
    fireEvent.click(screen.getByRole("button", { name: /^Agent$/ }));
    const sheet = screen.getByRole("dialog", { name: "Agent" });
    await waitFor(() => expect(within(sheet).getByRole("group", { name: /Built in/ })).toBeTruthy());
    fireEvent.click(within(sheet).getByRole("switch", { name: "Pause new runs" }));
    await waitFor(() => expect(within(sheet).getByRole("switch", { name: "Pause new runs" }).getAttribute("aria-checked")).toBe("true"));
    expect(api.fake.world.worker.paused).toBe(true);
  });

  it("says it can't reach PartyFact when a view fails to load, claims no sign-in state, and retries", async () => {
    // The runs failing (the errors scenario), or the approvals: never "Nothing needed from you"
    for (const [scenario, failing] of [["errors", "GET /api/floor"], ["runsInFlight", "GET /api/approvals"]] as const) {
      const api = createFakeApi(scenario);
      api.fake.world.failures[failing] = { status: 503, body: { detail: "Not answering." } };
      const { unmount } = renderFloor(api);
      await waitFor(() => expect(nextLine().textContent).toContain("Can't reach PartyFact."));
      expect(screen.getByRole("button", { name: /^Connections:/ }).getAttribute("aria-label")).toBe(
        "Connections: Databricks background sign-in unknown, GitHub unknown"
      );
      const before = api.fake.requests.filter((r) => r === failing).length;
      await act(async () => {
        fireEvent.click(within(nextLine()).getByRole("button", { name: "Try again" }));
      });
      expect(api.fake.requests.filter((r) => r === failing).length, scenario).toBe(before + 1);
      unmount();
    }
  });

  it("opens the Guardrails sheet from a run's guardrail line, with that run's counts (S6)", async () => {
    renderFloor(createFakeApi("needsApproval"), "#floor/run/run_04conn");
    const detail = await screen.findByRole("region", { name: "Run 04" });
    fireEvent.click(within(detail).getByRole("link", { name: "What these catch" }));
    await waitFor(() => expect(window.location.hash).toBe("#floor/guardrails/run_04conn"));
    const sheet = screen.getByRole("dialog", { name: "Guardrails" });
    expect(within(sheet).getByText("Run 04 · acme/connector")).toBeTruthy();
    expect(within(sheet).getByText("This run: 1 piece of content blocked.")).toBeTruthy();
    expect(within(sheet).getByRole("region", { name: "What these layers do not catch" })).toBeTruthy();
    // Closing it goes back to the run it was opened from
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(window.location.hash).toBe("#floor/run/run_04conn"));
  });

  it("runs on a fake scenario named in the hash (development builds only)", async () => {
    window.history.replaceState(null, "", "#floor?fake=firstRun");
    render(<FloorRoot />);
    // An empty install opens on the first-run tutorial (FirstRun.test.tsx)
    await waitFor(() => expect(nextLine().textContent).toContain("Connect Databricks and GitHub to start."));
    expect(screen.getByRole("heading", { name: "What do you want validated?" })).toBeTruthy();
  });

  it("notifies, once the owner opts in from the Agent sheet, when a run needs them while the tab is in the background (#260)", async () => {
    const shown: { title: string; body?: string; onclick: (() => void) | null }[] = [];
    class FakeNotification {
      static permission: NotificationPermission = "default";
      static requestPermission = vi.fn(async () => (FakeNotification.permission = "granted"));
      onclick: (() => void) | null = null;
      close = vi.fn();
      constructor(title: string, options: NotificationOptions) {
        shown.push(Object.assign(this, { title, body: options.body }));
      }
    }
    vi.stubGlobal("Notification", FakeNotification);
    vi.spyOn(window, "focus").mockImplementation(() => undefined);
    const hasFocus = vi.spyOn(document, "hasFocus").mockReturnValue(false);
    try {
      // On Home, the bare URL's page (#301): where a tab left in the background most likely is
      const api = createFakeApi("runsInFlight");
      renderFloor(api, "#home/agent");
      const sheet = await screen.findByRole("dialog", { name: "Agent" });
      const notify = await within(sheet).findByRole("switch", { name: "Notify me" });
      expect(notify.getAttribute("aria-checked")).toBe("false");
      await act(async () => fireEvent.click(notify));
      expect(FakeNotification.requestPermission).toHaveBeenCalledTimes(1);
      expect(notify.getAttribute("aria-checked")).toBe("true");
      expect(within(sheet).getByText(/^On\. PartyFact notifies you/)).toBeTruthy();

      // Run 08 asks the owner a question; the next read brings it
      api.fake.world.runs.find((r) => r.run_id === "run_08conn")!.state = "awaiting_input";
      api.fake.world.attention.push({ kind: "awaiting_input", id: "run_08conn", run_id: "run_08conn", question: "Which scope?" });
      await act(async () => window.dispatchEvent(new Event("focus")));
      await waitFor(() => expect(shown.map((n) => [n.title, n.body])).toEqual([["PartyFact · Run 08 needs you", "acme/connector: the agent asked you a question."]]));

      // A click brings the owner to that card on the Floor, with the sheet closed
      hasFocus.mockReturnValue(true);
      await act(async () => {
        shown[0].onclick?.();
        await new Promise((r) => setTimeout(r, 0));
      });
      expect(screen.queryByRole("dialog", { name: "Agent" })).toBeNull();
      expect(window.location.hash).toBe("#floor");
      await waitFor(() => expect(document.activeElement?.id).toBe("fp-card-question-run_08conn"));
    } finally {
      vi.unstubAllGlobals();
      vi.restoreAllMocks();
    }
  });
});
