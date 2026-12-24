import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { loadGsap } from "../motion/gsapMotion";
import { cardAnchorId } from "./approvalText";
import { FloorShell } from "./FloorShell";

// Floorplan S2 (#210, spec §2.5, §2.8): the agent panel on the Floor, on the in-memory fakes.

function renderFloor(api: FakeApi) {
  window.history.replaceState(null, "", "#floor");
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

const panel = () => screen.getByRole("complementary", { name: "Agent" });
const composer = () => screen.getByRole("textbox", { name: "Message to the agent" });
const stage = () => document.querySelector(".fp-stage") as HTMLElement;
const advance = (api: FakeApi, ms: number) => act(() => api.fake.advance(ms));

/**
 * Open the Floor and wait for every first read on a state, not a timer: the fake answers in
 * microtasks, and an async act returns only once React has no work left. A first test in a cold
 * file used to time out at waitFor's 1 s while the Floor was still rendering.
 */
async function openFloor(api: FakeApi) {
  await act(async () => void renderFloor(api));
}

async function say(text: string) {
  fireEvent.change(composer(), { target: { value: text } });
  await act(async () => void fireEvent.keyDown(composer(), { key: "Enter" }));
}

describe("AgentPanel", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("docks beside the Floor, streams a reply, and stretches over it for a wide table without moving focus", async () => {
    const api = createFakeApi("runsInFlight");
    await openFloor(api);
    expect(within(panel()).getByText(/Two more runs are on the line/)).toBeTruthy();
    expect(panel().dataset.size).toBe("dock");
    // The run chips under a reply focus that bay
    fireEvent.click(within(panel()).getByRole("button", { name: "Run 08" }));
    expect(window.location.hash).toBe("#floor/run/run_08conn");

    composer().focus();
    await say("compare the runs as a table");
    expect(within(panel()).getByText("compare the runs as a table")).toBeTruthy();
    await waitFor(() => expect(within(panel()).getByRole("status").textContent).toContain("Reading the runs · 0:0"));
    await advance(api, 2400);
    expect(within(panel()).getByTestId("a2ui-table")).toBeTruthy();
    expect(panel().dataset.size).toBe("wide");
    expect(stage().hasAttribute("inert")).toBe(true);
    expect(document.activeElement).toBe(composer());

    await advance(api, 600);
    await waitFor(() => expect(screen.getByTestId("agent-live").textContent).toBe("The agent replied."));
    // It stays wide while the owner reads; the next narrow reply brings it back to the dock
    await say("thanks, what next?");
    await advance(api, 2000);
    await waitFor(() => expect(panel().dataset.size).toBe("dock"));
    expect(stage().hasAttribute("inert")).toBe(false);
  });

  it("closes to the pill and opens again from the keyboard; a manual resize turns automatic stretching off", async () => {
    const api = createFakeApi("runsInFlight");
    await openFloor(api);
    expect(within(panel()).getByText(/Two more runs are on the line/)).toBeTruthy();

    fireEvent.keyDown(window, { key: "j", metaKey: true });
    expect(panel().dataset.size).toBe("pill");
    // The pill previews the last reply on one line; typing opens the dock and keeps the field
    expect(within(panel()).getByText(/^Two more runs are on the line/).closest(".fp-agent-preview")).toBeTruthy();
    expect(window.localStorage.getItem("pf-agent-panel")).toBe("pill");
    composer().focus();
    fireEvent.change(composer(), { target: { value: "c" } });
    expect(panel().dataset.size).toBe("dock");
    expect(document.activeElement).toBe(composer());

    // The sizes are named, the current one pressed (#291)
    const sizes = () => within(panel()).getByRole("group", { name: "Panel size" });
    const pressed = () =>
      within(sizes())
        .getAllByRole("button")
        .filter((b) => b.getAttribute("aria-pressed") === "true")
        .map((b) => b.textContent);
    expect(pressed()).toEqual(["Dock"]);
    fireEvent.click(within(sizes()).getByRole("button", { name: "Wide" }));
    expect(panel().dataset.size).toBe("wide");
    expect(pressed()).toEqual(["Wide"]);
    fireEvent.keyDown(window, { key: ".", metaKey: true });
    expect(panel().dataset.size).toBe("full");
    // Full keeps one mark per active run beside it
    const rail = screen.getByRole("navigation", { name: "Active runs" });
    expect(within(rail).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Run 10, Queued",
      "Run 09, Starting",
      "Run 08, Working",
      "Run 07, Publishing",
    ]);
    fireEvent.click(within(sizes()).getByRole("button", { name: "Dock" }));
    expect(panel().dataset.size).toBe("dock");

    // Resized by hand: a wide reply no longer stretches it
    await say("compare the runs as a table");
    await advance(api, 3000);
    await waitFor(() => expect(within(panel()).getByTestId("a2ui-table")).toBeTruthy());
    expect(panel().dataset.size).toBe("dock");
    // The way back to the pill says so
    fireEvent.click(within(panel()).getByRole("button", { name: "Collapse to the composer" }));
    expect(panel().dataset.size).toBe("pill");
  });

  it("decides a proposed run with S4's native card, shared with Needs you, never through the reply's A2UI", async () => {
    const api = createFakeApi("needsApproval");
    await openFloor(api);
    const card = within(panel()).getByRole("article", { name: /Start this run\?/ });
    expect(within(card).getAllByText(/acme\/share/).length).toBeGreaterThan(0);
    // The same decision sits in Needs you; only that copy is the bays' jump target
    expect(document.querySelectorAll(`#${cardAnchorId("proposal:3")}`)).toHaveLength(1);
    // The reply's own surface carries no decision control (D6, invariant 8)
    for (const surface of panel().querySelectorAll(".codaf-a2ui-surface")) {
      expect(within(surface as HTMLElement).queryByRole("button", { name: /approve|deny/i })).toBeNull();
    }

    await act(async () => void fireEvent.click(within(card).getByRole("button", { name: "Start run" })));
    expect(api.fake.requests).toContain("POST /api/proposals/3/approve");
    // Decided once, resolved in both places: a receipt under the turn, and gone from Needs you
    await waitFor(() => expect(within(panel()).getAllByText(/^Approved \d\d:\d\d$/)).toHaveLength(2));
    expect(stage().querySelector('[data-kind="run_proposal"]')).toBeNull();
    // The run it started is named on the turn
    await waitFor(() => expect(within(panel()).getByRole("button", { name: /^Run \d+$/ })).toBeTruthy());

    // A run the agent proposes in this chat gets its card at once, not at the next poll
    await say("validate acme/web: check the docs");
    await advance(api, 2500);
    const raised = await waitFor(() => within(panel()).getByRole("article", { name: /Start this run\?/ }));
    expect(within(raised).getAllByText(/acme\/web/).length).toBeGreaterThan(0);
  });

  it("says it is asking Genie One while Genie works, and keeps that line in the answer (#272, #269)", async () => {
    const api = createFakeApi("runsInFlight");
    await openFloor(api);
    await say("how many partners validated a connector this quarter?");
    await advance(api, 300);
    const line = "I'm going to gather context from Genie before I answer your question.";
    const turns = () => within(panel()).getAllByRole("listitem").filter((li) => li.dataset.kind === "agent");
    await waitFor(() => expect(turns().at(-1)!.textContent).toContain(line));
    expect(turns().at(-1)!.dataset.status).toBe("streaming");
    await advance(api, 3000);
    await waitFor(() => expect(turns().at(-1)!.dataset.status).toBe("done"));
    expect(within(turns().at(-1)!).getAllByText(line)).toHaveLength(1);
  });

  it("says a retired action on an old card isn't available here, instead of doing nothing (#269)", async () => {
    const api = createFakeApi("runsInFlight");
    const old = api.fake.world.conversation.turns.find((t) => t.role === "agent")!;
    // A card from before #274 removed `open_factory_form` from the catalog
    old.surface = {
      envelope_seq: 1,
      surface_id: old.turn_id,
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: old.turn_id,
          components: [
            { id: "b", component: "Button", props: { label: "Set up the repo", onClick: { "@call": "invoke_codaf_action", action: "open_factory_form" } } },
          ],
        },
      },
    } as typeof old.surface;
    await openFloor(api);
    await act(async () => void fireEvent.click(within(panel()).getByRole("button", { name: "Set up the repo" })));
    expect(screen.getByText("That action isn't available here.")).toBeTruthy();
    expect(api.fake.requests).not.toContain("POST /api/a2ui/event");
  });

  it("keeps each turn's decision as its receipt across a reload: from the view's 24 h, or looked up by id", async () => {
    const api = createFakeApi("needsApproval");
    const w = api.fake.world;
    // Decided three days ago: past the view's 24 h, so only `GET /api/approvals/{id}` knows it
    const old = { ...w.decisions[0], approval_id: "proposal:1", decided_at: new Date(w.now - 72 * 3_600_000).toISOString() };
    w.decisions.unshift(old);
    w.conversation.turns.find((t) => t.turn_id === "surf_f2b")!.approval_ids = ["proposal:1", "proposal:2"];
    await openFloor(api);

    const turn = screen.getByText("One run for", { exact: false }).closest("li")!;
    await waitFor(() => expect(within(turn).getAllByText(/^Approved \d\d:\d\d$/)).toHaveLength(2));
    expect(within(turn).queryByRole("article")).toBeNull();
    // Looked up once, and only the one the list no longer carries
    expect(api.fake.requests.filter((r) => r.startsWith("GET /api/approvals/"))).toEqual(["GET /api/approvals/proposal%3A1"]);
  });

  it("starts a new conversation from its menu after asking, and says so in plain words while a reply streams (#303)", async () => {
    const api = createFakeApi("runsInFlight");
    await openFloor(api);
    expect(within(panel()).getByText(/Two more runs are on the line/)).toBeTruthy();
    const more = within(panel()).getByRole("button", { name: "More" });
    const choose = async (label: string) => {
      fireEvent.click(more);
      const menu = within(panel()).getByRole("menu", { name: "Conversation" });
      await waitFor(() => expect(document.activeElement).toBe(within(menu).getAllByRole("menuitem")[0]));
      fireEvent.click(within(menu).getByRole("menuitem", { name: label }));
    };

    // Asked while a reply is still being written: the backend's 409, in plain words
    await say("what's next?");
    await choose("New conversation…");
    fireEvent.click(within(panel()).getByRole("button", { name: "Start new conversation" }));
    expect((await within(panel()).findByRole("alert")).textContent).toBe(
      "The agent is still replying. Start a new conversation once it has finished."
    );
    expect(within(panel()).getByText("what's next?")).toBeTruthy();

    await advance(api, 5000);
    fireEvent.click(within(panel()).getByRole("button", { name: "Start new conversation" }));
    await within(panel()).findByText("What do you want validated?");
    expect(within(panel()).queryByText("what's next?")).toBeNull();
    expect(within(panel()).queryByRole("group", { name: "Start a new conversation?" })).toBeNull();
    expect(screen.getByTestId("agent-live").textContent).toBe("New conversation started. The last one is under Earlier conversations.");
    expect(document.activeElement).toBe(composer());

    // The other item opens Agent settings on the list
    await choose("Earlier conversations");
    const sheet = await screen.findByRole("dialog", { name: "Agent" });
    const head = within(sheet).getByRole("heading", { name: /Earlier conversations/ });
    await waitFor(() => expect(document.activeElement).toBe(head));
    // Titled by its first message, with every message it had
    const row = await within(sheet).findByRole("button", { name: /validate acme\/connector: check the User-Agent/ });
    expect(row.textContent).toContain("3 messages");
    // Closing the sheet gives focus back to the menu button that opened it
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Agent" })).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(more));
  });

  it("does not stretch over the Floor while the owner is working on it", async () => {
    const api = createFakeApi("runsInFlight");
    await openFloor(api);
    await say("compare the runs as a table");
    const onFloor = stage().querySelector("button, a") as HTMLElement;
    onFloor.focus();
    await advance(api, 3000);
    await waitFor(() => expect(within(panel()).getByTestId("a2ui-table")).toBeTruthy());
    expect(panel().dataset.size).toBe("dock");
    expect(document.activeElement).toBe(onFloor);
  });

  // #265: the pill floats. Clamping and the stored spot's checks are composerSpot.test.ts's;
  // the drag itself runs in real Chrome (the first-session CUJ)
  it("moves the pill with its grip's arrow keys and remembers it; a double-click on its frame or Reset position puts it back", async () => {
    window.localStorage.setItem("pf-agent-panel", "pill");
    const api = createFakeApi("runsInFlight");
    const floor = renderFloor(api);
    await act(async () => {});
    const grip = within(panel()).getByRole("button", { name: "Move the agent composer" });
    const at = () => [panel().style.right, panel().style.bottom];
    // In the corner, where the sheet puts it: nothing inline, nothing to reset
    expect(at()).toEqual(["", ""]);
    expect(within(panel()).queryByRole("button", { name: "Reset position" })).toBeNull();

    fireEvent.keyDown(grip, { key: "ArrowLeft" });
    fireEvent.keyDown(grip, { key: "ArrowUp", shiftKey: true });
    expect(at()).toEqual(["32px", "88px"]);
    // A reload puts it back where the owner left it
    floor.unmount();
    renderFloor(api);
    await act(async () => {});
    expect(at()).toEqual(["32px", "88px"]);

    // A double-click in the field selects a word; on the frame it puts the pill back
    fireEvent.doubleClick(composer());
    expect(at()).toEqual(["32px", "88px"]);
    fireEvent.doubleClick(panel());
    expect(at()).toEqual(["", ""]);
    expect(window.localStorage.getItem("pf-agent-pill-spot")).toBeNull();

    const moved = within(panel()).getByRole("button", { name: "Move the agent composer" });
    fireEvent.keyDown(moved, { key: "ArrowLeft", shiftKey: true });
    fireEvent.click(within(panel()).getByRole("button", { name: "Reset position" }));
    expect(at()).toEqual(["", ""]);
    expect(within(panel()).queryByRole("button", { name: "Reset position" })).toBeNull();
    expect(document.activeElement).toBe(moved);

    // Opened, it is the dock in the gutter as ever: the spot is the pill's alone
    fireEvent.keyDown(moved, { key: "ArrowLeft" });
    fireEvent.change(composer(), { target: { value: "c" } });
    expect(panel().dataset.size).toBe("dock");
    expect(at()).toEqual(["", ""]);
    expect(within(panel()).queryByRole("button", { name: "Move the agent composer" })).toBeNull();
  });

  // #291: the open panel moves too, by its header and sideways only
  it("moves the open panel by its header's grip, apart from the pill; Full is the whole window; a double-click on the header or Reset position puts it back", async () => {
    await openFloor(createFakeApi("runsInFlight"));
    expect(panel().dataset.size).toBe("dock");
    const at = () => [panel().style.right, panel().style.bottom];
    // At the right edge, where the sheet puts it
    expect(at()).toEqual(["", ""]);
    const grip = within(panel()).getByRole("button", { name: "Move the agent panel" });
    fireEvent.keyDown(grip, { key: "ArrowLeft", shiftKey: true });
    fireEvent.keyDown(grip, { key: "ArrowUp", shiftKey: true });
    expect(at()).toEqual(["88px", ""]);
    expect(window.localStorage.getItem("pf-agent-panel-spot")).not.toBeNull();
    expect(window.localStorage.getItem("pf-agent-pill-spot")).toBeNull();

    // Wide keeps the spot; Full is the whole window, with nothing to move
    const size = (name: string) => fireEvent.click(within(panel()).getByRole("button", { name }));
    size("Wide");
    expect(at()).toEqual(["88px", ""]);
    // Full takes the grip away: focus on it goes on to the pressed size, not the page
    within(panel()).getByRole("button", { name: "Move the agent panel" }).focus();
    fireEvent.keyDown(window, { key: ".", metaKey: true });
    expect(panel().dataset.size).toBe("full");
    expect(at()).toEqual(["", ""]);
    expect(within(panel()).queryByRole("button", { name: "Move the agent panel" })).toBeNull();
    expect(document.activeElement?.textContent).toBe("Full");
    size("Dock");
    expect(at()).toEqual(["88px", ""]);

    // A double-click on the header puts it back; on a header button, or the conversation, not
    fireEvent.doubleClick(within(panel()).getByRole("button", { name: "Agent settings" }));
    fireEvent.doubleClick(composer());
    expect(at()).toEqual(["88px", ""]);
    fireEvent.doubleClick(within(panel()).getByRole("heading", { name: "Agent" }));
    expect(at()).toEqual(["", ""]);
    expect(window.localStorage.getItem("pf-agent-panel-spot")).toBeNull();

    const moved = within(panel()).getByRole("button", { name: "Move the agent panel" });
    fireEvent.keyDown(moved, { key: "ArrowLeft" });
    fireEvent.click(within(panel()).getByRole("button", { name: "Reset position" }));
    expect(at()).toEqual(["", ""]);
    expect(document.activeElement).toBe(moved);
  });

  it("clamps a remembered spot with the pill's own size once the first-run gate lets the panel appear", async () => {
    // The gate holds the panel (nothing drawn) while the runs load; then the pill appears
    const size = (px: number) =>
      function (this: HTMLElement) {
        return this.classList.contains("fp-agent") ? px : 0;
      };
    const w = vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(size(360));
    const h = vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(size(100));
    try {
      window.localStorage.setItem("pf-agent-panel", "pill");
      window.localStorage.setItem("pf-agent-pill-spot", JSON.stringify({ x: "left", dx: 40, y: "top", dy: 100 }));
      await openFloor(createFakeApi("runsInFlight"));
      // jsdom's window is 1024 x 768: 40 px from the left and 100 px from the top
      expect([panel().style.right, panel().style.bottom]).toEqual([`${1024 - 360 - 40}px`, `${768 - 100 - 100}px`]);
    } finally {
      w.mockRestore();
      h.mockRestore();
    }
  });

  // #309: a widening reveals with clip-path; narrowing back before it lands left the narrower
  // panel's left side hidden, and a press there (the header's double-click) hit the Floor below
  it("ends a widening's reveal when the panel narrows before it lands", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q === "(min-width: 1180px)", media: q, addEventListener() {}, removeEventListener() {} }));
    try {
      await loadGsap();
      await openFloor(createFakeApi("runsInFlight"));
      const size = (name: string) => fireEvent.click(within(panel()).getByRole("button", { name }));
      size("Full");
      expect(panel().style.clipPath).toMatch(/^inset\(/);
      size("Dock");
      expect(panel().style.clipPath).toBe("");
      // Closing does too (jsdom has no rect for the flight to the pill, so none plays)
      size("Full");
      size("Collapse to the composer");
      expect(panel().style.clipPath).toBe("");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
