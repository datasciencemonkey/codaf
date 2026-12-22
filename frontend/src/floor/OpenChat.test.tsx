import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";
import { clockTime } from "./runsModel";

// #316 (design 2026-12-22 "UI"): after its first task a run's worker stays up until the owner
// closes it. Its row says so, links the live chat, its PRs, the last push and a held push; Close
// asks first while the worker is mid-reply; a refusal is said on the row and Close stays;
// archiving an open chat closes it first. On the `chatOpen` fake, through the real client.

const NOW = Date.parse("2026-12-21T14:00:00Z");
const OMNI = (n: number) => `https://partner.cloud.databricks.com/omnigent/c/sess_${n}?o=7474`;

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

describe("an open worker chat on the Floor (#316)", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("says the chat is open and links the live chat, its PRs, the last push and why a push waits", async () => {
    renderFloor(createFakeApi("chatOpen", { now: NOW }));
    await settled();
    const shipped = within(row("run_44conn"));
    expect(shipped.getByText("Shipped · chat open")).toBeTruthy();
    expect(shipped.getByRole("link", { name: "Chat in Omni (opens in a new tab)" }).getAttribute("href")).toBe(OMNI(44));
    expect(shipped.getByRole("link", { name: "PR #44 (opens in a new tab)" })).toBeTruthy();
    expect(row("run_44conn").querySelector(".fp-chat-pushed")?.textContent).toBe(`PR updated ${clockTime(new Date(NOW - 3 * 60_000).toISOString())}`);
    expect(shipped.getByRole("button", { name: "Close run 44's chat" })).toBeTruthy();

    // Its PR merged while the chat was open: the follow-up PR, and a push the PR's own changes hold
    const merged = within(row("run_43conn"));
    expect(merged.getByText("Merged")).toBeTruthy();
    expect(merged.getByRole("link", { name: "Follow-up PR #47 (opens in a new tab)" }).getAttribute("href")).toBe("https://github.com/acme/connector/pull/47");
    expect(merged.getByText("Not on the PR yet: The PR changed on GitHub. Ask the worker to pull it in.")).toBeTruthy();

    // No changes, its worker still up: under Working, never folded away in Stopped
    const working = screen.getByRole("region", { name: /^Working/ });
    expect(within(row("run_45mcp")).getByText("No changes · chat open")).toBeTruthy();
    expect(working.contains(row("run_45mcp"))).toBe(true);

    // Closed: today's shipped line, with the read-only transcript and no Close
    const closed = within(row("run_42mcp"));
    expect(closed.getByRole("link", { name: "Open in Omni (opens in a new tab)" }).getAttribute("href")).toBe(OMNI(42));
    expect(closed.queryByRole("button", { name: /^Close/ })).toBeNull();
  });

  it("closes an idle chat at once, asks first while the worker is mid-reply, and says a refusal beside Close, which stays", async () => {
    const api = createFakeApi("chatOpen", { now: NOW });
    renderFloor(api);
    await settled();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Close run 44's chat" })));
    await waitFor(() => expect(screen.getByText("Closing run 44's chat. Anything new goes to the PR first.")).toBeTruthy());
    await waitFor(() => expect(within(row("run_44conn")).getByText("Shipped · closing the chat")).toBeTruthy());

    // Mid-reply: the first press asks, Keep chatting steps back, Stop and close confirms
    fireEvent.click(screen.getByRole("button", { name: "Close run 45's chat" }));
    const ask = screen.getByRole("group", { name: "Close run 45's chat?" });
    expect(ask.textContent).toContain("The worker is mid-reply. Closing stops that reply");
    expect(document.activeElement?.textContent).toBe("Keep chatting");
    fireEvent.click(within(ask).getByRole("button", { name: "Keep chatting" }));
    expect(api.fake.requests.filter((r) => r === "POST /api/runs/run_45mcp/close")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Close run 45's chat" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Stop and close" })));
    expect(api.fake.world.chats?.run_45mcp.state).toBe("closing");

    // Today's backend answers every close 409: its words on the row, and Close is still there
    api.fake.world.failures["POST /api/runs/run_43conn/close"] = { status: 409, body: { detail: "This run has no open chat." } };
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Close run 43's chat" })));
    await waitFor(() => expect(within(row("run_43conn")).getByRole("status").textContent).toBe("This run has no open chat."));
    const again = screen.getByRole("button", { name: "Close run 43's chat" }) as HTMLButtonElement;
    expect(again.disabled).toBe(false);
    expect(within(row("run_43conn")).getByRole("link", { name: "Chat in Omni (opens in a new tab)" })).toBeTruthy();
  });

  it("archives an open chat by closing it first, and archives nothing when the close is refused", async () => {
    const api = createFakeApi("chatOpen", { now: NOW });
    renderFloor(api, "#floor/run/run_44conn");
    await settled();
    api.fake.world.failures["POST /api/runs/run_44conn/close"] = { status: 409, body: { detail: "This run has no open chat." } };
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Close run 44's chat and archive it" })));
    await waitFor(() => expect(screen.getByText("This run has no open chat.")).toBeTruthy());
    expect(api.fake.requests).not.toContain("POST /api/runs/run_44conn/archive");

    delete api.fake.world.failures["POST /api/runs/run_44conn/close"];
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Close run 44's chat and archive it" })));
    await waitFor(() => expect(screen.getByText("Run 44 is in the Archive.")).toBeTruthy());
    const writes = api.fake.requests.filter((r) => r.startsWith("POST /api/runs/run_44conn/"));
    expect(writes.slice(-2)).toEqual(["POST /api/runs/run_44conn/close", "POST /api/runs/run_44conn/archive"]);

    // Closed, but the archive refused: it says both, and the run is read again (no Close left)
    window.location.hash = "#floor/run/run_43conn";
    api.fake.world.failures["POST /api/runs/run_43conn/archive"] = { status: 409, body: { detail: "Try again in a minute." } };
    await act(async () => fireEvent.click(await screen.findByRole("button", { name: "Close run 43's chat and archive it" })));
    await waitFor(() => expect(screen.getByText("Closing run 43's chat, but it wasn't archived: Try again in a minute.")).toBeTruthy());
    await waitFor(() => expect(screen.queryByRole("button", { name: "Close run 43's chat" })).toBeNull());
  });
});
