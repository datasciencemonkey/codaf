import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";
import { SHARED_NOTICE } from "./RunTerminal";
import { CONTROL_COPY } from "./terminalModel";
import type { ScreenSetup } from "./terminalScreen";

// Open terminal on a focused bay (#349; design 2026-12-23 "UX", "Edge cases"), on the
// `openTerminal` fake through the real client. jsdom can't draw xterm, so the screen is a
// recorder; the hardened screen itself is `terminalScreen.test.ts`'s.

type Drawn = { calls: string[]; setup: ScreenSetup; typing: ((data: string) => void) | null };
const drawn = vi.hoisted(() => [] as Drawn[]);
vi.mock("./terminalScreen", async (original) => ({
  ...(await original<typeof import("./terminalScreen")>()),
  loadXtermScreen: async (_host: HTMLElement, setup: ScreenSetup) => {
    const calls: string[] = [];
    const rec: Drawn = { calls, setup, typing: null };
    drawn.push(rec);
    return {
      write: (b: Uint8Array) => calls.push(new TextDecoder().decode(b)),
      reset: () => calls.push("reset"),
      resize: (c: number, r: number) => calls.push(`resize ${c}x${r}`),
      fit: () => {},
      input: (onData: ((data: string) => void) | null) => {
        rec.typing = onData;
        calls.push(onData ? "input on" : "input off");
      },
      focus: () => calls.push("focus"),
      dispose: () => {},
    };
  },
}));

function renderFloor(api: FakeApi, runId: string) {
  window.history.replaceState(null, "", `#floor/run/${runId}`);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

async function openTerminal(n: string) {
  await waitFor(() => expect(screen.getByRole("region", { name: `Run ${n}` })).toBeTruthy());
  fireEvent.click(await screen.findByRole("button", { name: `Open terminal: run ${n}, view-only` }));
  return within(screen.getByRole("region", { name: `Terminal, run ${n}` }));
}

type Panel = ReturnType<typeof within>;

/** Take control the owner's way: the button, what it means, then yes. Returns what it says. */
async function takeControl(panel: Panel, n: string) {
  fireEvent.click(await panel.findByRole("button", { name: "Take control" }));
  const ask = panel.getByRole("group", { name: `Take control of run ${n}'s worker?` });
  const said = ask.textContent ?? "";
  fireEvent.click(within(ask).getByRole("button", { name: "Take control" }));
  await waitFor(() => expect(panel.getByText(CONTROL_COPY.inControl)).toBeTruthy());
  return said;
}

/** The line beside the screen that says what just happened to control. */
const said = (panel: Panel) => panel.queryByTestId("term-said")?.textContent ?? null;
const last = (api: FakeApi) => JSON.parse(api.fake.terminals[0].sent.at(-1) ?? "null");

describe("Open terminal on a run (#349)", () => {
  afterEach(() => {
    drawn.length = 0;
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("is offered only where the run view offers it, and says why when it can't open", async () => {
    const off = createFakeApi("openTerminal");
    off.fake.world.runTerminal = false; // the app's flag off: the view offers nothing
    const { unmount } = renderFloor(off, "run_50conn");
    await waitFor(() => expect(screen.getByRole("region", { name: "Run 50" })).toBeTruthy());
    expect(screen.queryByRole("button", { name: /^Open terminal/ })).toBeNull();
    unmount();

    renderFloor(createFakeApi("openTerminal"), "run_56mcp");
    const button = (await screen.findByRole("button", { name: "Open terminal: run 56, view-only" })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(document.getElementById(button.getAttribute("aria-describedby")!)?.textContent).toBe(
      "This run's worker isn't an Omni session, so it has no terminal."
    );
  });

  it("watches view-only at the pane's size, asks before a link, and Escape closes only the panel", async () => {
    const api = createFakeApi("openTerminal");
    const open = vi.fn();
    vi.stubGlobal("open", open);
    renderFloor(api, "run_50conn");
    const panel = await openTerminal("50");

    await waitFor(() => expect(panel.getByText("Watching · view-only")).toBeTruthy());
    expect(panel.getByText("80×24")).toBeTruthy();
    expect(drawn[0].calls).toContain("resize 80x24");
    expect(drawn[0].calls.some((c) => c.includes("Welcome to Claude Code"))).toBe(true);
    expect(panel.getByRole("link", { name: "Open in Omni (opens in a new tab)" }).getAttribute("href")).toBe(
      "https://partner.cloud.databricks.com/omnigent/c/sess_50?o=7474"
    );
    expect(panel.queryByRole("note")).toBeNull(); // its own Sandbox: no one else is in it

    // Copy SSH command on the Sandbox id (#359); where the clipboard is refused, it is shown
    fireEvent.click(panel.getByRole("button", { name: "Copy SSH command" }));
    await waitFor(() => expect(panel.getByText(/^databricks sandbox ssh /).textContent).toBe("databricks sandbox ssh pf-run-50-0a1b2c3d4e"));

    // A link in the worker's screen: its real host first, then a new tab with no opener
    act(() => drawn[0].setup.onLink(new URL("https://evil.example/login?next=/")));
    const ask = panel.getByRole("group", { name: "Open a link from the worker's screen?" });
    expect(within(ask).getByText("evil.example")).toBeTruthy();
    fireEvent.click(within(ask).getByRole("button", { name: "Open link" }));
    expect(open).toHaveBeenCalledWith("https://evil.example/login?next=/", "_blank", "noopener,noreferrer");

    // The viewer sent the relay nothing at all: no input, no resize, no reply to a ping
    act(() => api.fake.terminals[0].emit({ event: "terminal_ping", data: { at: new Date().toISOString() } }));
    expect(api.fake.terminals.flatMap((s) => s.sent)).toEqual([]);
    fireEvent.keyDown(panel.getByText("Watching · view-only"), { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Terminal, run 50" })).toBeNull();
    expect(screen.getByRole("region", { name: "Run 50" })).toBeTruthy();
    expect(document.activeElement?.textContent).toBe("Open terminal");
  });

  it("says who else can reach a shared Sandbox's session, and when the pane came by the direct path", async () => {
    renderFloor(createFakeApi("openTerminal"), "run_51conn");
    const shared = await openTerminal("51");
    await waitFor(() => expect(shared.getByText("Watching · view-only")).toBeTruthy());
    expect(shared.getByRole("note").textContent).toBe(SHARED_NOTICE);

    act(() => {
      window.history.pushState(null, "", "#floor/run/run_54mcp");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    const direct = await openTerminal("54");
    await waitFor(() => expect(direct.getByText("Watching · view-only")).toBeTruthy());
    expect(direct.getByText("Pane resolved inside the Sandbox")).toBeTruthy();
    expect(direct.queryByRole("note")).toBeNull();
  });

  it("names the cause and a next step when it can't attach", async () => {
    const api = createFakeApi("openTerminal");
    renderFloor(api, "run_55shar");
    const panel = await openTerminal("55");
    const why = "Omni isn't answering, so the worker's screen can't be reached right now.";
    // Over the screen, and said once in the panel's live region
    await waitFor(() => expect(panel.getByText(why, { selector: ".fp-term-state p" })).toBeTruthy());
    expect(panel.getByRole("status").textContent).toBe(why);
    expect(panel.getByRole("link", { name: "Open in Omni (opens in a new tab)" })).toBeTruthy();
    fireEvent.click(panel.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.fake.terminals).toHaveLength(2));
    await waitFor(() => expect(panel.getByRole("button", { name: "Try again" })).toBeTruthy());
  });

  it("takes control after saying what it means, types into the pane and hands back: the direct path, its run alone", async () => {
    const api = createFakeApi("openTerminal");
    renderFloor(api, "run_54mcp");
    const panel = await openTerminal("54");
    const meaning = await takeControl(panel, "54");
    expect(meaning).toContain("Esc interrupts it");
    expect(meaning).toContain("waits and is sent when the worker finishes");
    expect(meaning).toContain("aren't checked by guardrails");
    // The keys go to the worker: the screen takes input now, focused, one binary frame per key
    const rec = drawn[0];
    expect(rec.calls).toEqual(expect.arrayContaining(["input on", "focus"]));
    expect(panel.getByRole("group", { name: "Run 54's worker screen, in control" })).toBeTruthy();
    act(() => rec.typing!("ls\r"));
    expect(api.fake.terminals[0].input).toEqual(["ls\r"]);
    // Escape in the screen is the worker's (the interrupt), never the panel's close; F6 leaves
    fireEvent.keyDown(panel.getByRole("group", { name: "Run 54's worker screen, in control" }), { key: "Escape" });
    expect(screen.getByRole("region", { name: "Terminal, run 54" })).toBeTruthy();
    act(() => rec.setup.onLeave!());
    expect(document.activeElement?.textContent).toBe("Hand back");

    fireEvent.click(panel.getByRole("button", { name: "Hand back" }));
    expect(last(api)).toEqual({ type: "hand_back" });
    await waitFor(() => expect(said(panel)).toBe("You handed back control. Watching, view-only."));
    expect(rec.typing).toBeNull();
    expect(panel.queryByText(CONTROL_COPY.inControl)).toBeNull();
    // The keyboard is back on Take control, not lost to the page
    await waitFor(() => expect(document.activeElement).toBe(panel.getByRole("button", { name: "Take control" })));
  });

  it("holds what is typed mid-turn until the worker finishes, with Discard, and asks before a Ctrl-C", async () => {
    const api = createFakeApi("openTerminal");
    renderFloor(api, "run_50conn");
    const panel = await openTerminal("50");
    await takeControl(panel, "50");
    act(() => api.fake.advance(1000)); // Omnigent's first reading of the turn
    expect(panel.getByText("Worker mid-turn")).toBeTruthy();
    const rec = drawn[0];

    act(() => rec.typing!("fix the flaky test"));
    const held = panel.getByRole("group", { name: "Held input" });
    expect(within(held).getByText(CONTROL_COPY.held)).toBeTruthy();
    expect(within(held).getByText("fix the flaky test")).toBeTruthy();
    fireEvent.click(within(held).getByRole("button", { name: "Discard" }));
    expect(last(api)).toEqual({ type: "discard_held" });
    expect(panel.queryByRole("group", { name: "Held input" })).toBeNull();

    act(() => rec.typing!("rerun it\r"));
    expect(panel.getByRole("group", { name: "Held input" })).toBeTruthy();
    act(() => api.fake.advance(60_000)); // the worker's turn ends: what was held goes
    await waitFor(() => expect(said(panel)).toBe("Sent what you typed while the worker was mid-turn."));
    expect(panel.queryByRole("group", { name: "Held input" })).toBeNull();

    // Ctrl-C asks first with the safe answer focused; Escape answers no and keeps the panel
    act(() => rec.typing!("\x03"));
    const ask = panel.getByRole("alertdialog", { name: "Send Ctrl-C to the worker?" });
    expect(ask.textContent).toContain(CONTROL_COPY.confirm);
    expect(document.activeElement?.textContent).toBe("Don't send");
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(last(api)).toEqual({ type: "cancel", action: "interrupt" });
    expect(panel.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByRole("region", { name: "Terminal, run 50" })).toBeTruthy();
    act(() => rec.typing!("\x03"));
    fireEvent.click(panel.getByRole("button", { name: "Send Ctrl-C" }));
    expect(last(api)).toEqual({ type: "confirm", action: "interrupt" });
    await waitFor(() => expect(said(panel)).toBe("Sent Ctrl-C to the worker."));
  });

  it("in a shared Sandbox says who could see the screen, warns on a ! command, and says why control went back to view", async () => {
    const api = createFakeApi("openTerminal");
    renderFloor(api, "run_51conn");
    const panel = await openTerminal("51");
    expect(await takeControl(panel, "51")).toContain(CONTROL_COPY.sharedInControl);
    expect(panel.getByRole("note").textContent).toBe(CONTROL_COPY.sharedInControl);
    const bang = { selector: ".fp-term-bang" };
    expect(panel.queryByText(CONTROL_COPY.unguarded, bang)).toBeNull();
    act(() => drawn[0].typing!("!git status\r"));
    expect(panel.getByText(CONTROL_COPY.unguarded, bang)).toBeTruthy();
    expect(panel.getByRole("status").textContent).toBe(CONTROL_COPY.unguarded);

    act(() => api.fake.advance(5 * 60_000)); // five minutes without typing
    await waitFor(() => expect(said(panel)).toBe("Nothing was typed for a while, so control went back to view. Take control to type again."));
    expect(panel.queryByText(CONTROL_COPY.inControl)).toBeNull();
    expect(panel.queryByText(CONTROL_COPY.unguarded, bang)).toBeNull();
    expect(panel.getByRole("note").textContent).toBe(SHARED_NOTICE);
  });

  it("says why it can't take control instead of offering it", async () => {
    const api = createFakeApi("openTerminal");
    // Signed out of secure code: the direct path, and this Sandbox holds other runs
    api.fake.world.secureCode = { state: "signed_out", renewsUntil: null, flowId: null };
    renderFloor(api, "run_51conn");
    const panel = await openTerminal("51");
    await waitFor(() => expect(panel.getByText("Watching · view-only")).toBeTruthy());
    expect(panel.getByText(/^Other runs are active in this Sandbox, so without Omni the terminal is view-only here/)).toBeTruthy();
    expect(panel.queryByRole("button", { name: "Take control" })).toBeNull();
  });
});
