import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import type { ConnectionsView } from "../api/views";
import type { ConnectionFlows } from "../state/useConnectionFlows";
import type { ViewState } from "../state/useView";
import { ConnectionsPopover } from "./ConnectionsPopover";
import { FloorShell } from "./FloorShell";

// Floorplan S3 (#211): both sign-ins side by side (spec §2.6, §6.5), the hairline that joins
// them, and focus on the one thing needed.

const NOW = new Date(2026, 11, 21, 14, 0);
const TOMORROW_1803 = new Date(2026, 11, 22, 18, 3).toISOString();

function view(over: { background?: Partial<ConnectionsView["databricks"]["background"]>; github?: Partial<ConnectionsView["github"]>; missing?: string[] } = {}): ConnectionsView {
  return {
    owner: { user_name: "you@partner.com", display_name: null },
    workspace_host: "partner.cloud.databricks.com",
    allowed_link_hosts: ["github.com", "partner.cloud.databricks.com"],
    dev_mode: false,
    databricks: {
      background: { state: "on", expires_at: TOMORROW_1803, unavailable_reason: null, ...over.background },
      flow: null,
    },
    github: { state: "connected", login: "partner-dev", flow: null, ...over.github },
    missing_tools: over.missing ?? [],
    ready_for_runs: true,
  };
}

function flowsFor(v: ConnectionsView): ConnectionFlows {
  const noop = vi.fn();
  return {
    databricks: { background: v.databricks.background, flow: null, busy: null, error: null, restart: false },
    github: { state: v.github.state, login: v.github.login, flow: null, busy: null, error: null, restart: false },
    announcement: "",
    startDatabricks: noop,
    confirmDatabricks: noop,
    cancelDatabricks: noop,
    signOutDatabricks: noop,
    startGitHub: noop,
    cancelGitHub: noop,
    disconnectGitHub: noop,
  };
}

function show(v: ConnectionsView, flows = flowsFor(v)) {
  const connections: ViewState<ConnectionsView> = { view: v, error: null, slice: { load: async () => () => {} } };
  return render(<ConnectionsPopover connections={connections} flows={flows} now={NOW} />);
}

const card = (name: string) => screen.getByRole("region", { name });

describe("ConnectionsPopover", () => {
  beforeEach(() => vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }));
  afterEach(() => vi.useRealTimers());

  it("shows who you are, how long runs keep going and who GitHub knows you as, joined by one hairline", () => {
    const { container } = show(view({ missing: ["git"] }));
    const db = card("Databricks");
    expect(db.textContent).toContain("Signed in as you@partner.com");
    expect(within(db).getByText("Runs keep going until 18:03 tomorrow.")).toBeTruthy();
    expect(within(db).getByText("This install is missing git. Ask whoever installed PartyFact.")).toBeTruthy();
    expect(within(db).getByRole("button", { name: "Sign in again" }).className).not.toContain("is-needed");
    expect(within(db).getByRole("button", { name: "Sign out" })).toBeTruthy();
    const gh = card("GitHub");
    expect(gh.textContent).toContain("Connected as partner-dev");
    expect(within(gh).getByRole("button", { name: "Disconnect" })).toBeTruthy();
    expect((container.querySelector(".fp-conns") as HTMLElement).dataset.joined).toBe("true");
  });

  it("keeps the dot on and the hairline drawn while the owner signs in again: runs keep going meanwhile", () => {
    const v = view();
    const flows = flowsFor(v);
    flows.databricks!.flow = {
      flow_id: "sc_flow_2",
      user_code: "QWRT-7XKD",
      verification_uri: "https://partner.cloud.databricks.com/oidc/v1/device",
      expires_at: TOMORROW_1803,
      step: "enter_confirmation",
      error: null,
    };
    const { container } = show(v, flows);
    expect(within(card("Databricks")).getByText("QWRT-7XKD")).toBeTruthy();
    expect(card("Databricks").dataset.mark).toBe("on");
    expect((container.querySelector(".fp-conns") as HTMLElement).dataset.joined).toBe("true");
  });

  it("leads with what is needed: Connect GitHub first, filled in ink, and focus goes there", async () => {
    const v = view({ background: { state: "off", expires_at: null }, github: { state: "disconnected", login: null } });
    const flows = flowsFor(v);
    const { container } = show(v, flows);
    await act(async () => vi.advanceTimersByTime(0));
    const connect = within(card("GitHub")).getByRole("button", { name: "Connect GitHub" });
    expect(document.activeElement).toBe(connect);
    expect(connect.className).toContain("is-needed");
    expect(within(card("GitHub")).getByText("Needed so runs can open pull requests.")).toBeTruthy();
    const signIn = within(card("Databricks")).getByRole("button", { name: "Sign in with a code" });
    expect(within(card("Databricks")).getByText("Sign in with a code so runs keep going for 24 hours.")).toBeTruthy();
    // The words agree with the open dot and the button (#269): not signed in, as who
    expect(card("Databricks").textContent).toContain("Not signed in yet. Your workspace account: you@partner.com.");
    expect(card("Databricks").textContent).not.toContain("Signed in as");
    expect((container.querySelector(".fp-conns") as HTMLElement).dataset.joined).toBe("false");
    // Lava stays on the Next line: nothing here is a Lava fill
    expect(container.querySelector(".fp-next-action")).toBeNull();
    act(() => connect.click());
    expect(flows.startGitHub).toHaveBeenCalledTimes(1);
    expect(signIn).toBeTruthy();
  });

  it("says plainly when a sign-in can't be offered here, with nothing to press", () => {
    show(
      view({
        background: { state: "unavailable", expires_at: null, unavailable_reason: null },
        github: { state: "not_set_up", login: null },
      })
    );
    expect(
      within(card("Databricks")).getByText("Signing in with a code isn't turned on for this workspace. Ask your admin.")
    ).toBeTruthy();
    expect(within(card("GitHub")).getByText("GitHub isn't set up on this install. Ask whoever installed PartyFact.")).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });
});

describe("Connections on the Floor (nothing connected, walkthrough over)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    window.history.replaceState(null, "", "#floor");
    // The first-run stage draws these cards inline instead (FirstRun.test.tsx)
    window.localStorage.setItem("pf-first-run-done", "1");
  });
  afterEach(() => {
    vi.useRealTimers();
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("Connect on the Next line opens the popover with the GitHub code; approving moves focus on to Databricks", async () => {
    const tick = (ms = 0) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
    const api = createFakeApi("firstRun");
    render(
      <ApiProvider api={api}>
        <FloorShell />
      </ApiProvider>
    );
    await tick();
    const next = screen.getByTestId("next-line");
    expect(next.textContent).toContain("Connect GitHub so runs can open pull requests.");
    fireEvent.click(within(next).getByRole("button", { name: "Connect" }));
    await tick();
    const dialog = screen.getByRole("dialog", { name: "Connections" });
    expect(within(dialog).getByText("C461-CF3C")).toBeTruthy();
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Copy the code C461-CF3C" }));

    // The fake GitHub approves on the second poll (2 s apart)
    await tick(4_000);
    expect(within(dialog).getByRole("region", { name: "GitHub" }).textContent).toContain("Connected as partner-dev");
    expect(screen.getByRole("button", { name: /^Connections:/ }).getAttribute("aria-label")).toContain("GitHub connected");
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Sign in with a code" }));
    expect(next.textContent).toContain("Sign in with a code so runs keep going for 24 hours.");
  });
});
