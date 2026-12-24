import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";
import { SHARED_NOTICE } from "./RunTerminal";
import type { ScreenSetup } from "./terminalScreen";

// Open terminal on a focused bay (#349; design 2026-12-23 "UX", "Edge cases"), on the
// `openTerminal` fake through the real client. jsdom can't draw xterm, so the screen is a
// recorder; the hardened screen itself is `terminalScreen.test.ts`'s.

const drawn = vi.hoisted(() => [] as { calls: string[]; setup: ScreenSetup }[]);
vi.mock("./terminalScreen", async (original) => ({
  ...(await original<typeof import("./terminalScreen")>()),
  loadXtermScreen: async (_host: HTMLElement, setup: ScreenSetup) => {
    const calls: string[] = [];
    drawn.push({ calls, setup });
    return {
      write: (b: Uint8Array) => calls.push(new TextDecoder().decode(b)),
      reset: () => calls.push("reset"),
      resize: (c: number, r: number) => calls.push(`resize ${c}x${r}`),
      fit: () => {},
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

  it("watches view-only at the pane's size, copies the Sandbox id's SSH command, asks before a link, and Escape closes only the panel", async () => {
    const api = createFakeApi("openTerminal");
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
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

    await act(async () => fireEvent.click(panel.getByRole("button", { name: "Copy SSH command" })));
    expect(writeText).toHaveBeenCalledWith("databricks sandbox ssh pf-run-run-50conn-0a1b2c3d4e");
    expect(panel.getByRole("button", { name: "Copied" })).toBeTruthy();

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
});
