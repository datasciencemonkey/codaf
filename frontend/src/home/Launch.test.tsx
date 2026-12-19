import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { formatRenewsUntil } from "../auth/SecureCodeSignIn";
import { peekChatHandoff, saveLaunchDraft, takeChatHandoff } from "./handoff";
import { Launch } from "./Launch";
import {
  createFakeSecureCodeClient,
  FAKE_FLOW,
  fakeFailure,
  type FakeSecureCodeClient,
} from "./secureCodeClient.fake";

// Design spec §7: the Launch page on the fake secure-code client. Every §7.2 state is one row of
// the table below, reached the way the owner reaches it.

const RENEWS = Math.floor(new Date(2026, 11, 20, 14, 5).getTime() / 1000);
const NOT_ENABLED =
  "Device code sign-in isn't enabled on this workspace. A workspace admin can turn it on in " +
  "Workspace settings → Previews → Device code authorization.";

const step = () => screen.getByRole("region", { name: "Sign in" });
const signInButton = () => screen.getByRole("button", { name: /^Sign in (with secure code|again)$/ });
const confirmBox = () => screen.getByLabelText(/confirmation code/i);

async function mount(fake: FakeSecureCodeClient) {
  const view = render(<Launch client={fake} />);
  await waitFor(() => expect(step().dataset.state).not.toBe("loading"));
  // The first settled status moves focus (§7.4) in a passive effect, which can run after the DOM
  // shows the state; wait for it, so a test's own focus is never overtaken by it
  await waitFor(() => expect(document.activeElement).not.toBe(document.body));
  return view;
}

async function openCode() {
  fireEvent.click(signInButton());
  await waitFor(() => expect(step().dataset.state).toBe("code"));
}

async function finish(code: string) {
  fireEvent.change(confirmBox(), { target: { value: code } });
  fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Finish sign-in" })).not.toHaveProperty("disabled", true));
}

interface Row {
  state: string;
  reach: (fake: FakeSecureCodeClient) => Promise<void>;
  session?: "signed_in" | "sign_in_again";
  shows: string[];
  button?: { name: string; disabled: boolean };
  done: boolean;
  pulse: boolean;
  focus?: () => HTMLElement;
  readout: [string, string][];
}

const SIGNED_OUT_READOUT: [string, string][] = [
  ["Identity", "owner@partner.com"],
  ["Reach", "OBO, limited"],
  ["Runs", "Need the secure-code sign-in"],
];

const TABLE: Row[] = [
  {
    state: "signed out",
    reach: async () => {},
    shows: ["Workers: running as you (OBO, limited)"],
    button: { name: "Sign in with secure code", disabled: false },
    done: false,
    pulse: false,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "starting",
    reach: async (fake) => {
      fake.hold();
      fireEvent.click(signInButton());
      await waitFor(() => expect(step().dataset.state).toBe("starting"));
    },
    shows: ["Workers: running as you (OBO, limited)"],
    button: { name: "Sign in with secure code", disabled: true },
    done: false,
    pulse: false,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "code issued",
    reach: openCode,
    shows: [
      "1. Open",
      FAKE_FLOW.verificationUri,
      "2. Enter this code",
      FAKE_FLOW.userCode,
      "3. Paste the confirmation code Databricks shows you",
    ],
    button: { name: "Finish sign-in", disabled: false },
    done: false,
    pulse: true,
    focus: confirmBox,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "wrong confirmation code, tries left",
    reach: async () => {
      await openCode();
      await finish("WRONG1");
    },
    shows: ["That code didn't match. 2 tries left.", FAKE_FLOW.userCode],
    button: { name: "Finish sign-in", disabled: false },
    done: false,
    pulse: true,
    focus: confirmBox,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "device code invalid",
    reach: async (fake) => {
      await openCode();
      fake.confirmFailure = fakeFailure(
        "invalid_device_code",
        "This sign-in code is no longer valid. Start again.",
        { restart: true }
      );
      fireEvent.change(confirmBox(), { target: { value: fake.confirmationCode } });
      fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
      await waitFor(() => expect(step().dataset.state).toBe("signed-out"));
    },
    shows: ["Workers: running as you (OBO, limited)", "That sign-in expired. Start again."],
    button: { name: "Sign in with secure code", disabled: false },
    done: false,
    pulse: false,
    focus: signInButton,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "three wrong tries",
    reach: async () => {
      await openCode();
      await finish("WRONG1");
      await finish("WRONG2");
      fireEvent.change(confirmBox(), { target: { value: "WRONG3" } });
      fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
      await waitFor(() => expect(step().dataset.state).toBe("signed-out"));
    },
    shows: ["Workers: running as you (OBO, limited)", "That sign-in expired. Start again."],
    button: { name: "Sign in with secure code", disabled: false },
    done: false,
    pulse: false,
    focus: signInButton,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "device code not enabled",
    reach: async (fake) => {
      fake.startFailure = fakeFailure("not_enabled", NOT_ENABLED);
      fireEvent.click(signInButton());
      await waitFor(() => expect(step().dataset.state).toBe("not-enabled"));
    },
    shows: ["Workers: running as you (OBO, limited)", NOT_ENABLED],
    button: { name: "Sign in with secure code", disabled: true },
    done: false,
    pulse: false,
    // The only button is disabled, so focus goes to the reason
    focus: () => within(step()).getByText(NOT_ENABLED),
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "wrong confirmation code, last try",
    reach: async () => {
      await openCode();
      await finish("WRONG1");
      await finish("WRONG2");
    },
    shows: ["That code didn't match. 1 try left."],
    button: { name: "Finish sign-in", disabled: false },
    done: false,
    pulse: true,
    focus: confirmBox,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "sign-in that cannot be saved (a restart that is not an expiry)",
    reach: async (fake) => {
      await openCode();
      fake.confirmFailure = fakeFailure("store_error", "CoDAF couldn't save the sign-in. Start again.", {
        restart: true,
      });
      fireEvent.change(confirmBox(), { target: { value: fake.confirmationCode } });
      fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
      await waitFor(() => expect(step().dataset.state).toBe("signed-out"));
    },
    shows: ["Workers: running as you (OBO, limited)", "CoDAF couldn't save the sign-in. Start again."],
    button: { name: "Sign in with secure code", disabled: false },
    done: false,
    pulse: false,
    focus: signInButton,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "signed in",
    session: "signed_in",
    reach: async () => {},
    shows: [`Signed in as you · all-apis · renews until ${formatRenewsUntil(RENEWS, new Date())}`],
    button: { name: "Sign out", disabled: false },
    done: true,
    pulse: false,
    focus: () => screen.getByLabelText("What do you want validated?"),
    readout: [
      ["Identity", "owner@partner.com"],
      ["Reach", "all-apis"],
      ["Renews until", formatRenewsUntil(RENEWS, new Date())],
    ],
  },
  {
    state: "signed out with Sign out",
    session: "signed_in",
    reach: async () => {
      // A real click focuses the button; jsdom's does not
      screen.getByRole("button", { name: "Sign out" }).focus();
      fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
      await waitFor(() => expect(step().dataset.state).toBe("signed-out"));
    },
    shows: ["Workers: running as you (OBO, limited)"],
    button: { name: "Sign in with secure code", disabled: false },
    done: false,
    pulse: false,
    focus: signInButton,
    readout: SIGNED_OUT_READOUT,
  },
  {
    state: "sign-out that fails",
    session: "signed_in",
    reach: async (fake) => {
      fake.signOutFailure = fakeFailure("server", "PartyFact had a problem. Try again.");
      // A real click focuses the button; jsdom's does not
      screen.getByRole("button", { name: "Sign out" }).focus();
      fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
      await within(step()).findByText("PartyFact had a problem. Try again.");
    },
    shows: ["PartyFact had a problem. Try again."],
    button: { name: "Sign out", disabled: false },
    done: true,
    pulse: false,
    focus: () => screen.getByRole("button", { name: "Sign out" }),
    readout: [
      ["Identity", "owner@partner.com"],
      ["Reach", "all-apis"],
      ["Renews until", formatRenewsUntil(RENEWS, new Date())],
    ],
  },
  {
    state: "expired",
    session: "sign_in_again",
    reach: async () => {},
    shows: ["Your sign-in has expired."],
    button: { name: "Sign in again", disabled: false },
    done: false,
    pulse: false,
    readout: SIGNED_OUT_READOUT,
  },
];

function readoutRows(): [string, string][] {
  const table = screen.getByRole("table", { name: "This install" });
  return within(table)
    .getAllByRole("row")
    .map((tr) => within(tr).getAllByRole("cell").map((c) => c.textContent ?? "") as [string, string]);
}

describe("Launch sign-in states (design spec §7.2)", () => {
  afterEach(() => {
    window.sessionStorage.clear();
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it.each(TABLE)("$state", async (row) => {
    const fake = createFakeSecureCodeClient({
      renewsUntil: RENEWS,
      session: row.session
        ? {
            state: row.session,
            renewsUntil: row.session === "signed_in" ? RENEWS : null,
            scopes: row.session === "signed_in" ? ["all-apis", "offline_access"] : [],
          }
        : undefined,
    });
    const { container } = await mount(fake);
    await row.reach(fake);

    for (const text of row.shows) expect(within(step()).getByText(text)).toBeTruthy();
    if (row.button) {
      const button = within(step()).getByRole("button", { name: row.button.name });
      expect(button).toHaveProperty("disabled", row.button.disabled);
    }
    expect(step().dataset.done, "step circle filled with Lava").toBe(String(row.done));
    expect(container.querySelector(".pf-stage-detector")?.getAttribute("data-pulse"), "ring 1 pulses").toBe(
      row.pulse ? "ring-1" : null
    );
    if (row.focus) await waitFor(() => expect(document.activeElement).toBe(row.focus!()));
    expect(readoutRows()).toEqual(row.readout);
    // The page holds only the user code and the URL: never the flow id (or any token)
    expect(container.innerHTML).not.toContain(FAKE_FLOW.flowId);
    await act(async () => fake.release());
  });
});

describe("Launch install readout (design spec §7.3, #163)", () => {
  afterEach(() => window.sessionStorage.clear());

  it("adds the rows the backend reported and reads them again after sign-in", async () => {
    const reads: number[] = [];
    const installStatus = vi.fn(async () => {
      reads.push(reads.length);
      return {
        sandboxes: reads.length === 1
          ? { state: "needs_sign_in" as const, error: null }
          : { state: "reachable" as const, error: null },
        judge: { warehouseId: null, block: 0.9, flag: 0.8 },
        tracing: { state: "unknown" as const },
      };
    });
    const fake = createFakeSecureCodeClient({ renewsUntil: RENEWS });
    render(<Launch client={fake} installStatus={installStatus} />);
    await waitFor(() =>
      expect(readoutRows().slice(3)).toEqual([
        ["Sandboxes", "Checked after the secure-code sign-in"],
        ["Injection judge", "Warehouse auto-discovered in the Sandbox · blocks ≥ 0.9, flags 0.8–0.9"],
        ["Tracing", "Unknown: the app can't check it"],
      ])
    );
    await openCode();
    fireEvent.change(confirmBox(), { target: { value: fake.confirmationCode } });
    fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
    await waitFor(() => expect(readoutRows()[3]).toEqual(["Sandboxes", "Reachable"]));
    expect(installStatus).toHaveBeenCalledTimes(2);
  });
});

describe("Launch request (design spec §7.4)", () => {
  afterEach(() => {
    window.sessionStorage.clear();
    window.localStorage.clear();
    takeChatHandoff();
  });

  it("opens with what was typed on Home, and focuses sign-in while signed out", async () => {
    saveLaunchDraft({ text: "Validate github.com/acme/mcp", track: "mcpm" });
    await mount(createFakeSecureCodeClient());
    const field = screen.getByLabelText("What do you want validated?") as HTMLInputElement;
    expect(field.value).toBe("Validate github.com/acme/mcp");
    expect(field.placeholder).toBe("Validate my MCP server for MCPM");
    expect(screen.getByRole("button", { name: "MCPM" }).getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => expect(document.activeElement).toBe(signInButton()));
    expect(screen.getByText("You can chat now. Starting a run needs the secure-code sign-in.")).toBeTruthy();
  });

  it("accepts Home's bare {text} draft on the default track", async () => {
    window.sessionStorage.setItem("pf-launch-draft", JSON.stringify({ text: "Validate acme" }));
    await mount(createFakeSecureCodeClient());
    expect((screen.getByLabelText("What do you want validated?") as HTMLInputElement).value).toBe("Validate acme");
    expect(screen.getByRole("button", { name: "Connected ISV" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("moves the highlighted quadrant and the placeholder with the track; Not sure yet lights none", async () => {
    const { container } = await mount(createFakeSecureCodeClient());
    const field = screen.getByLabelText("What do you want validated?") as HTMLInputElement;
    // The detector lights the pressed track's quadrant and name; there are no runs on Launch
    const lit = () => container.querySelector(".pf-det-label-on")?.textContent ?? null;
    expect(lit()).toBe("CONNECTED ISV");
    expect(container.querySelectorAll("[data-mark]")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Delta Sharing" }));
    expect(field.placeholder).toBe("Validate my share for Delta Sharing");
    expect(lit()).toBe("DELTA SHARING");
    fireEvent.click(screen.getByRole("button", { name: "Not sure yet" }));
    expect(lit()).toBeNull();
    expect(container.querySelector(".pf-det-sector-on")).toBeNull();
  });

  it("enables the vertex with text and hands {text, track} to Chat, signed out too", async () => {
    window.location.hash = "#launch";
    await mount(createFakeSecureCodeClient());
    const vertex = screen.getByRole("button", { name: "Launch the agent" });
    expect(vertex).toHaveProperty("disabled", true);
    fireEvent.click(screen.getByRole("button", { name: "Built-On" }));
    fireEvent.change(screen.getByLabelText("What do you want validated?"), {
      target: { value: "  Validate acme.io for Built-On  " },
    });
    expect(vertex).toHaveProperty("disabled", false);
    fireEvent.click(vertex);
    expect(peekChatHandoff()).toEqual({ text: "  Validate acme.io for Built-On  ", track: "built_on" });
    expect(window.location.hash).toBe("#workspace");
    // Nothing of the request is left in the URL or in the draft
    expect(window.location.href).not.toContain("acme");
    expect(window.sessionStorage.length).toBe(0);
  });

  it("copies the user code and shows Copied for 1.5 s", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await mount(createFakeSecureCodeClient());
    await openCode();
    vi.useFakeTimers();
    try {
      fireEvent.click(screen.getByRole("button", { name: "Copy the code" }));
      await act(async () => {});
      expect(writeText).toHaveBeenCalledWith(FAKE_FLOW.userCode);
      expect(screen.getByRole("button", { name: "Copy the code" }).textContent).toBe("Copied");
      act(() => vi.advanceTimersByTime(1500));
      expect(screen.getByRole("button", { name: "Copy the code" }).textContent).toBe("Copy");
    } finally {
      vi.useRealTimers();
      Reflect.deleteProperty(navigator, "clipboard");
    }
  });
});

describe("Launch motion (design spec §9)", () => {
  const motionOn = () =>
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: false,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
    takeChatHandoff();
  });

  it("fills the step circle and flashes the rings when sign-in succeeds, and not when it was already signed in", async () => {
    const fake = createFakeSecureCodeClient({ renewsUntil: RENEWS });
    const { container, unmount } = await mount(fake);
    const stage = container.querySelector<HTMLElement>(".pf-stage")!;
    await openCode();
    fireEvent.change(confirmBox(), { target: { value: fake.confirmationCode } });
    fireEvent.click(screen.getByRole("button", { name: "Finish sign-in" }));
    await waitFor(() => expect(step().dataset.state).toBe("signed-in"));
    expect(stage.dataset.flash).toBe("signin");
    // 5 × 70 ms + 300 ms, then the rings are as drawn
    await waitFor(() => expect(stage.dataset.flash).toBeUndefined(), { timeout: 1500 });
    unmount();

    const again = await mount(
      createFakeSecureCodeClient({
        session: { state: "signed_in", renewsUntil: RENEWS, scopes: ["all-apis"] },
      }),
    );
    expect(step().dataset.state).toBe("signed-in");
    expect(again.container.querySelector("[data-flash]")).toBeNull();
  });

  it("expands the vertex ring for 420 ms on submit, then hands the request to Chat", async () => {
    motionOn();
    window.location.hash = "#launch";
    const { container } = await mount(createFakeSecureCodeClient());
    fireEvent.change(screen.getByLabelText("What do you want validated?"), {
      target: { value: "Validate acme" },
    });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.click(screen.getByRole("button", { name: "Launch the agent" }));
    expect(container.querySelector(".pf-beam")!.hasAttribute("data-fire")).toBe(true);
    expect(peekChatHandoff()).toBeNull();
    act(() => vi.advanceTimersByTime(420));
    expect(peekChatHandoff()).toEqual({ text: "Validate acme", track: "connected_isv" });
    expect(window.location.hash).toBe("#workspace");
  });

  it("arrives from Home's vertex with the ring expansion, and fades its copy in without a view transition", async () => {
    motionOn();
    vi.resetModules();
    const { loadGsap } = await import("../motion/gsapMotion");
    const motion = await import("./motion");
    const { Launch: FreshLaunch } = await import("./Launch");
    await loadGsap();
    motion.launchFromHome(() => undefined, true);
    expect(motion.peekArrival()).toBe("fade");

    const { container } = render(<FreshLaunch client={createFakeSecureCodeClient()} />);
    expect(container.querySelector(".pf-beam")!.hasAttribute("data-fire")).toBe(true);
    expect(container.querySelector<HTMLElement>(".pf-steps")!.style.opacity).toBe("0");
    expect(motion.peekArrival()).toBeNull();
    await waitFor(() => expect(step().dataset.state).not.toBe("loading"));
  });
});
