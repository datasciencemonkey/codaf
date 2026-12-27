import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";

// The validation view (#378): what a partner's build shows and asks for, and the switch a
// developer build adds. The routes a partner's build has: tests/test_app_and_route_audit.py.

function renderApp(api: FakeApi, hash = "") {
  window.history.replaceState(null, "", hash || window.location.pathname);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

/** A Marketplace install: `/api/me` says developer mode is off. */
function partnerApi(): FakeApi {
  const api = createFakeApi("runsInFlight");
  api.fake.world.me.developer_mode = false;
  return api;
}

const settled = (api: FakeApi) => waitFor(() => expect(api.fake.requests).toContain("GET /api/conversation"));
const PARTNER_READS = ["GET /api/agent", "GET /api/conversation", "GET /api/me", "GET /api/validations"];
const viewSwitch = () => screen.findByRole("group", { name: "View" });
const pick = async (name: string) => fireEvent.click(within(await viewSwitch()).getByRole("button", { name }));

describe("the validation view", () => {
  beforeEach(() => window.localStorage.removeItem("pf-view"));
  afterEach(() => {
    vi.useRealTimers();
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("is a partner's whole app: no switch even with a stored choice, no factory control, and only routes that exist", async () => {
    window.localStorage.setItem("pf-view", "developer");
    const api = partnerApi();
    // An old link to a run lands here too
    renderApp(api, "#floor/run/run_05conn");
    await screen.findByText("A demo recording");
    const home = screen.getByTestId("validation-home");
    await settled(api);
    expect(window.location.hash).toBe("#validations");
    expect(home.textContent).toContain("A demo recording");
    expect(home.textContent).toContain("An architecture diagram");
    expect(home.textContent).not.toMatch(/passed|certified|Databricks verified/i);
    expect(screen.queryByRole("group", { name: "View" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Connections/ })).toBeNull();
    expect(screen.queryByText(/Can't reach/)).toBeNull();

    // The Agent sheet: skills to read, what it learned and the conversations; nothing about runs
    fireEvent.click(screen.getByRole("button", { name: /^Agent$/ }));
    const sheet = screen.getByRole("dialog", { name: "Agent" });
    await within(sheet).findByRole("switch", { name: "Built-in skills" });
    await waitFor(() => expect(api.fake.requests).toContain("GET /api/conversation/earlier"));
    expect(within(sheet).getAllByRole("heading", { level: 3 }).map((h) => h.textContent?.replace(/\d+$/, ""))).toEqual([
      "Skills",
      "What I've learned",
      "Memory",
      "Earlier conversations",
    ]);
    expect(within(sheet).queryAllByText(/sandbox|github|sign in|(new|every|next|later) runs?/i).map((e) => e.textContent)).toEqual([]);
    expect(within(sheet).queryByRole("button", { name: /^Remove (?!preference)/ })).toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });

    fireEvent.click(within(home).getByRole("button", { name: "Ask the agent" }));
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Message to the agent");
    expect([...new Set(api.fake.requests)].sort()).toEqual([...PARTNER_READS, "GET /api/conversation/earlier"].sort());
  });

  it("asks for nothing on a timer: an open page makes no request for an hour, in either build", async () => {
    vi.useFakeTimers();
    for (const developerMode of [false, true]) {
      const api = createFakeApi("connecting");
      api.fake.world.me.developer_mode = developerMode;
      const { unmount } = renderApp(api);
      await act(() => vi.advanceTimersByTimeAsync(100));
      if (developerMode) {
        // Not even after the Floor was up, with a GitHub sign-in waiting and its poll running
        await act(async () => fireEvent.click(screen.getByRole("button", { name: "Developer" })));
        await act(() => vi.advanceTimersByTimeAsync(100));
        await act(() => vi.advanceTimersByTimeAsync(20_000));
        expect(api.fake.requests.filter((r) => r === "GET /api/floor").length).toBeGreaterThan(1);
        expect(api.fake.requests).toContain("POST /api/github/auth/poll");
        await act(async () => fireEvent.click(screen.getByRole("button", { name: "Validation" })));
      } else {
        expect([...new Set(api.fake.requests)].sort()).toEqual(PARTNER_READS);
      }
      const before = api.fake.requests.length;
      await act(() => vi.advanceTimersByTimeAsync(3_600_000));
      expect(api.fake.requests.slice(before)).toEqual([]);
      unmount();
    }
  });

  it("switches in a developer build, remembers it, and keeps the conversation and a streaming reply", async () => {
    const api = createFakeApi("runsInFlight");
    const first = renderApp(api);
    await screen.findByTestId("validation-home");
    expect(within(await viewSwitch()).getByRole("button", { name: "Validation" }).getAttribute("aria-pressed")).toBe("true");
    await settled(api);
    // Nothing of the developer's was read for it
    expect(api.fake.requests).not.toContain("GET /api/floor");

    const box = screen.getByRole("textbox", { name: "Message to the agent" });
    fireEvent.change(box, { target: { value: "What should the recording show?" } });
    await act(async () => fireEvent.keyDown(box, { key: "Enter" }));
    await screen.findByText("What should the recording show?");
    const streams = () => api.fake.requests.filter((r) => r.includes("/stream/") || r.includes("/events")).length;
    const opened = streams();
    fireEvent.change(box, { target: { value: "a draft" } });

    await pick("Developer");
    expect(window.localStorage.getItem("pf-view")).toBe("developer");
    await waitFor(() => expect(screen.getByTestId("home-next").textContent).toContain("runs working"));
    expect(window.location.hash).toBe("#home");
    // The same field, draft and all: the panel was never unmounted
    expect(screen.getByRole("textbox", { name: "Message to the agent" })).toBe(box);
    expect((box as HTMLTextAreaElement).value).toBe("a draft");

    fireEvent.click(screen.getByRole("link", { name: "Open the Floor" }));
    await pick("Validation");
    expect(await screen.findByTestId("validation-home")).toBeTruthy();
    expect(screen.queryByTestId("next-line")).toBeNull();
    // The reply it was streaming all along lands, on its one stream
    await act(async () => api.fake.advance(60_000));
    await waitFor(() => expect(screen.getByTestId("agent-live").textContent).toBe("The agent replied."));
    expect(streams()).toBe(opened);

    // Back to where the owner was on the developer side, and a reload opens there
    await pick("Developer");
    await waitFor(() => expect(window.location.hash).toBe("#floor"));
    first.unmount();
    renderApp(api);
    expect(await screen.findByTestId("home")).toBeTruthy();
  });

  it("says it can't reach PartyFact, whatever view was chosen, and recovers with Try again", async () => {
    window.localStorage.setItem("pf-view", "developer");
    const api = createFakeApi("runsInFlight");
    api.fake.world.failures["GET /api/me"] = { status: 503, body: { detail: "Not answering." } };
    renderApp(api, "#floor");
    expect((await screen.findByRole("alert")).textContent).toContain("Can't reach PartyFact.");
    delete api.fake.world.failures["GET /api/me"];
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    // The server has a developer view after all: the owner's choice holds, where they were
    expect(await screen.findByTestId("next-line")).toBeTruthy();
    expect(window.location.hash).toBe("#floor");
  });
});
