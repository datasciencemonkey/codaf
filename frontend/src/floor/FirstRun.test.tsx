import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { startTurn } from "../api/fake/conversation.fake";
import { FloorShell } from "./FloorShell";

// Floorplan S6 (#224, spec §2.9): the empty Floor is the tutorial level. Each station's own
// condition is tested in firstRunStep.test.ts; these check what the Floor offers at each step.

function renderFloor(api: FakeApi) {
  window.history.replaceState(null, "", "#floor");
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

/** The firstRun scenario with both sign-ins already done: the Ask step. */
function connectedFirstRun(): FakeApi {
  const api = createFakeApi("firstRun");
  const w = api.fake.world;
  w.github.login = "partner-dev";
  w.secureCode = { state: "signed_in", renewsUntil: Math.floor(w.now / 1000) + 20 * 3600, flowId: null };
  return api;
}

const nextLine = () => screen.getByTestId("next-line");

/**
 * Click the button the moment a render draws it, before React runs that render's effects. React's
 * scheduler yields to the browser between the two once a render takes over 5 ms (a slow device, a
 * loaded test machine); a clock that moves 10 ms per read makes it yield after every task, so the
 * click lands in that gap every time.
 */
let watching: MutationObserver | null = null;

function clickWhenDrawn(name: string): Promise<void> {
  const now = performance.now.bind(performance);
  let t = now();
  const slowClock = vi.spyOn(performance, "now").mockImplementation(() => (t = Math.max(now(), t + 10)));
  return new Promise((resolve) => {
    const observer = (watching = new MutationObserver(() => {
      const button = screen.queryByRole("button", { name });
      if (!button) return;
      observer.disconnect();
      fireEvent.click(button);
      slowClock.mockRestore();
      resolve();
    }));
    observer.observe(document.body, { childList: true, subtree: true });
  });
}
const track = () => screen.getByRole("list", { name: "Your first run" });
const turns = (api: FakeApi) => api.fake.requests.filter((r) => r === "POST /api/a2ui/turn").length;

describe("FirstRun", () => {
  afterEach(() => {
    // A button that never drew must not leave the slow clock or the observer to later tests
    watching?.disconnect();
    vi.restoreAllMocks();
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("makes the empty Floor the tutorial: five stations, both sign-ins inline, the composer and its examples", async () => {
    const api = createFakeApi("firstRun");
    const { container } = renderFloor(api);
    await waitFor(() => expect(nextLine().textContent).toContain("Connect Databricks and GitHub to start."));

    expect(within(track()).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "01Connect, now",
      "02Ask, not yet",
      "03Approve, not yet",
      "04Watch, not yet",
      "05Collect, not yet",
    ]);
    expect(screen.getByText("You can ask questions now. Starting a run needs both sign-ins.")).toBeTruthy();
    // The two sign-ins act inline, so the Next line has no button and nothing is Lava at rest
    expect(within(nextLine()).queryByRole("button")).toBeNull();
    expect(screen.getByRole("region", { name: "Databricks" })).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "GitHub" })).getByRole("button", { name: "Connect GitHub" })).toBeTruthy();
    expect(screen.getByText("Your first run appears here.", { exact: false })).toBeTruthy();
    // The empty sections wait for the first send
    expect(screen.queryByRole("region", { name: /Working/ })).toBeNull();

    // An example fills the composer and never sends; its "org/repo" is selected to type over
    fireEvent.click(screen.getByRole("button", { name: "validate org/repo: check the User-Agent" }));
    const field = screen.getByRole("textbox", { name: "Message to the agent" }) as HTMLInputElement;
    expect(field.value).toBe("validate org/repo: check the User-Agent");
    await waitFor(() => expect(field.value.slice(field.selectionStart ?? 0, field.selectionEnd ?? 0)).toBe("org/repo"));
    expect(turns(api)).toBe(0);
    // With text to send and no Next-line action, the send is the one Lava element
    expect(container.querySelector(".fp-beam")?.hasAttribute("data-primary")).toBe(true);

    // The rings are the guardrails
    fireEvent.click(screen.getByRole("button", { name: "What the rings are" }));
    expect(window.location.hash).toBe("#floor/guardrails");
  });

  it("hands the first message to the agent panel, then gives the Floor its normal shape under the track", async () => {
    const api = connectedFirstRun();
    renderFloor(api);
    await waitFor(() => expect(nextLine().textContent).toContain("Ask the agent to validate a repo."));
    expect(screen.getByText("Databricks and GitHub are connected. Runs can start.")).toBeTruthy();
    expect(within(track()).getAllByRole("listitem")[0].textContent).toBe("01Connect, done");
    // One composer on screen: the agent panel holds its pill back while the stage owns it
    const [field] = screen.getAllByRole("textbox", { name: "Message to the agent" });
    expect(screen.getAllByRole("textbox", { name: "Message to the agent" })).toHaveLength(1);

    fireEvent.change(field, { target: { value: "validate acme/connector: check the User-Agent" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
    });

    // The panel sent it, through its own conversation, and opened to show it
    expect(turns(api)).toBe(1);
    const panel = screen.getByRole("complementary", { name: "Agent" });
    expect(within(panel).getByText("validate acme/connector: check the User-Agent")).toBeTruthy();
    const strip = await screen.findByRole("region", { name: "First run" });
    await waitFor(() => expect(within(strip).getAllByRole("listitem")[1].textContent).toBe("02Ask, done"));
    expect(screen.getAllByRole("textbox", { name: "Message to the agent" })).toEqual([within(panel).getByRole("textbox")]);
    expect(screen.getByRole("region", { name: /Working/ })).toBeTruthy();
  });

  it("takes the owner to the card it waits on with Show me", async () => {
    const api = connectedFirstRun();
    // Asked (the strip, not the stage), and the agent's proposal waits in Needs you
    startTurn(api.fake.world, "validate acme/connector: check the User-Agent");
    api.fake.world.attention.push({
      kind: "proposed_run",
      id: "proposal:7",
      intake_id: 7,
      summary: "The agent wants to start one run",
      tickets: [{ issue_number: 1, title: "check the User-Agent", body_hash: "sha256:1", paths: [], depends_on: [], est_usd: 0.5, approved: false }],
    });
    renderFloor(api);
    const strip = await screen.findByRole("region", { name: "First run" });
    fireEvent.click(await within(strip).findByRole("button", { name: "Show me" }));
    expect(document.activeElement?.textContent).toContain("Start this run?");
  });

  it("fills Connect from the two sign-ins, and says which required tool the install is missing", async () => {
    const api = connectedFirstRun();
    api.fake.world.setup.tools.git.installed = false;
    renderFloor(api);
    await waitFor(() => expect(within(track()).getAllByRole("listitem")[0].textContent).toBe("01Connect, done"));
    expect(
      screen.getByText("Databricks and GitHub are connected. This install is missing git: ask whoever installed PartyFact.")
    ).toBeTruthy();
  });

  it("on a phone, hands off into the bottom sheet over an inert Floor", async () => {
    const phone = (query: string) =>
      ({ matches: query.includes("max-width: 640px"), media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList;
    vi.stubGlobal("matchMedia", phone);
    try {
      renderFloor(connectedFirstRun());
      const field = await screen.findByRole("textbox", { name: "Message to the agent" });
      fireEvent.change(field, { target: { value: "validate acme/connector: check the User-Agent" } });
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "Send" }));
      });
      await screen.findByRole("region", { name: "First run" });
      expect(screen.getByRole("complementary", { name: "Agent" }).dataset.size).toBe("dock");
      expect((document.querySelector(".fp-stage") as HTMLElement).hasAttribute("inert")).toBe(true);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("ends for good when skipped, even as it first shows, and never shows to an install that already has runs", async () => {
    const skipped = clickWhenDrawn("Skip the walkthrough");
    const { unmount } = renderFloor(createFakeApi("firstRun"));
    await skipped;
    await waitFor(() => expect(nextLine().textContent).toContain("Connect GitHub so runs can open pull requests."));
    expect(screen.queryByRole("list", { name: "Your first run" })).toBeNull();
    expect(window.localStorage.getItem("pf-first-run-done")).toBe("1");
    unmount();

    window.localStorage.removeItem("pf-first-run-done");
    window.localStorage.removeItem("pf-first-run-started");
    renderFloor(createFakeApi("runsInFlight"));
    await waitFor(() => expect(nextLine().textContent).toContain("runs working"));
    expect(screen.queryByRole("list", { name: "Your first run" })).toBeNull();
    // Written once the runs are read (an effect after that render)
    await waitFor(() => expect(window.localStorage.getItem("pf-first-run-done")).toBe("1"));
  });
});
