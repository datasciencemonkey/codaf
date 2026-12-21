import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { RunView, TurnView } from "../api/types";
import { GENIE_PREAMBLE, TurnList, type TurnListProps } from "./TurnList";

// Floorplan S2 (#210, spec §2.5, §2.8): the conversation, newest at the bottom.

const NOW = Date.parse("2026-12-21T15:00:07Z");

function turn(id: string, role: TurnView["role"], over: Partial<TurnView> = {}): TurnView {
  return {
    turn_id: id,
    role,
    created_at: "2026-12-21T15:00:00Z",
    text: role === "owner" ? `asked ${id}` : null,
    surface:
      role === "agent"
        ? ({
            envelope_seq: 1,
            surface_id: id,
            message: {
              version: "1.0",
              updateComponents: { surfaceId: id, components: [{ id: "t", component: "Text", props: { text: `reply ${id}` } }] },
            },
          } as TurnView["surface"])
        : null,
    status: "done",
    activity: null,
    started_at: role === "agent" ? "2026-12-21T15:00:00Z" : null,
    error: null,
    approval_ids: [],
    run_ids: [],
    ...over,
  };
}

function list(turns: TurnView[], over: Partial<TurnListProps> = {}) {
  const props: TurnListProps = {
    turns,
    now: NOW,
    workspaceHost: "partner.cloud.databricks.com",
    runs: [{ run_id: "run_08conn", seq: 8 } as RunView],
    hasOlder: false,
    loadingOlder: false,
    onLoadOlder: vi.fn(),
    onFocusRun: vi.fn(),
    onRetry: vi.fn(),
    onAction: vi.fn(),
    renderApproval: (id) => <p>approval card {id}</p>,
    ...over,
  };
  return { props, ...render(<TurnList {...props} />) };
}

describe("TurnList", () => {
  it("draws the owner's words and the agent's reply, with run chips that focus the bay and native approval cards", () => {
    const { props } = list([
      turn("a:owner", "owner", { created_at: "2026-12-20T09:00:00Z" }),
      turn("a", "agent", { created_at: "2026-12-20T09:00:01Z" }),
      turn("b:owner", "owner"),
      turn("b", "agent", {
        run_ids: ["run_08conn"],
        approval_ids: ["proposal:3"],
        // The main agent titles its card with the owner's own words: drawn once, not twice
        surface: {
          envelope_seq: 1,
          surface_id: "b",
          message: {
            version: "1.0",
            updateComponents: {
              surfaceId: "b",
              components: [
                { id: "root", component: "Card", props: { title: "asked b:owner" }, children: [{ id: "t", component: "Text", props: { text: "reply b" } }] },
              ],
            },
          },
        } as TurnView["surface"],
      }),
    ]);
    const items = screen.getAllByRole("listitem");
    // A day divider between yesterday's turns and today's
    expect(items.map((li) => li.dataset.kind)).toEqual(["day", "owner", "agent", "day", "owner", "agent"]);
    expect(within(items[4]).getByText("asked b:owner")).toBeTruthy();
    expect(within(items[5]).getByText("reply b")).toBeTruthy();
    expect(within(items[5]).queryByText("asked b:owner")).toBeNull();
    expect(within(items[5]).getByText("approval card proposal:3")).toBeTruthy();
    fireEvent.click(within(items[5]).getByRole("button", { name: "Run 08" }));
    expect(props.onFocusRun).toHaveBeenCalledWith("run_08conn");
  });

  it("says a run the turn started waits on the sign-in to start (#272, #269)", () => {
    const held = { run_id: "run_09", seq: 9, state: "queued", needs_you: { reason: "sign_in", approval_ids: [] } } as unknown as RunView;
    const going = { run_id: "run_08conn", seq: 8, state: "running", needs_you: null } as unknown as RunView;
    list([turn("d:owner", "owner"), turn("d", "agent", { run_ids: ["run_09", "run_08conn"] })], { runs: [held, going] });
    const runs = document.querySelector(".fp-turn-runs") as HTMLElement;
    expect(runs.textContent).toBe("Run 09 ↗Sign in to startRun 08 ↗");
  });

  it("shows the step label and the elapsed time until the reply streams, then a caret; an error offers Try again", () => {
    const waiting = turn("c", "agent", { surface: null, status: "streaming", activity: "Asking Genie" });
    const { rerender, props } = list([turn("c:owner", "owner"), waiting]);
    expect(screen.getByRole("status").textContent).toBe("The agent is working. Asking Genie · 0:07");

    rerender(<TurnList {...props} turns={[turn("c:owner", "owner"), { ...waiting, activity: null }]} />);
    expect(screen.getByRole("status").textContent).toContain("Thinking · 0:07");

    rerender(<TurnList {...props} turns={[turn("c:owner", "owner"), turn("c", "agent", { status: "streaming" })]} />);
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByText("reply c")).toBeTruthy();
    expect(document.querySelector(".fp-caret")).not.toBeNull();

    const failed = turn("c", "agent", { surface: null, status: "error", error: "Couldn't finish that reply. Try again." });
    rerender(<TurnList {...props} turns={[turn("c:owner", "owner"), failed]} />);
    expect(document.querySelector(".fp-caret")).toBeNull();
    expect(screen.getByRole("alert").textContent).toContain("Couldn't finish that reply. Try again.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(props.onRetry).toHaveBeenCalledWith("c");
  });

  it("keeps PartyFact's Genie line in the turn while Genie's own card stands in for the reply (#272, #269)", () => {
    const card = (seq: number, texts: string[]) =>
      ({
        envelope_seq: seq,
        surface_id: "g",
        message: {
          version: "1.0",
          updateComponents: { surfaceId: "g", components: texts.map((text, i) => ({ id: `m${i}`, component: "Markdown", props: { text } })) },
        },
      }) as TurnView["surface"];
    const lead = () => screen.queryAllByText(GENIE_PREAMBLE);
    const asking = turn("g", "agent", { status: "streaming", surface: card(1, [GENIE_PREAMBLE]) });
    const { rerender, props } = list([turn("g:owner", "owner"), asking]);
    expect(lead()).toHaveLength(1);

    // Genie One's card has no such line: the turn keeps it above, once
    const genie = { ...asking, surface: card(2, ["12 partners validated a connector this quarter."]) };
    rerender(<TurnList {...props} turns={[turn("g:owner", "owner"), genie]} />);
    expect(lead()).toHaveLength(1);
    expect(screen.getByText("12 partners validated a connector this quarter.")).toBeTruthy();

    // The final card leads with it itself: still once
    const done = { ...genie, status: "done" as const, surface: card(3, [GENIE_PREAMBLE, "12 partners, per Genie One."]) };
    rerender(<TurnList {...props} turns={[turn("g:owner", "owner"), done]} />);
    expect(lead()).toHaveLength(1);
  });

  it("takes the Genie line only from PartyFact's own leading block, never from words inside a reply", () => {
    const quoted = `The agent once said: ${GENIE_PREAMBLE}`;
    const surface = (seq: number, text: string) =>
      ({
        envelope_seq: seq,
        surface_id: "q",
        message: { version: "1.0", updateComponents: { surfaceId: "q", components: [{ id: "m", component: "Markdown", props: { text } }] } },
      }) as TurnView["surface"];
    const first = turn("q", "agent", { status: "streaming", surface: surface(1, quoted) });
    const { rerender, props } = list([turn("q:owner", "owner"), first]);
    rerender(<TurnList {...props} turns={[turn("q:owner", "owner"), { ...first, surface: surface(2, "Something else.") }]} />);
    expect(screen.queryByText(GENIE_PREAMBLE)).toBeNull();
  });

  it("mounts only the newest turns, shows earlier ones on request, then loads older pages", () => {
    const turns = ["1", "2", "3"].flatMap((n) => [turn(`${n}:owner`, "owner"), turn(n, "agent")]);
    const { props, rerender } = list(turns, { cap: 4, hasOlder: true });
    expect(screen.getAllByRole("listitem").filter((li) => li.dataset.kind !== "day")).toHaveLength(4);
    expect(screen.queryByText("asked 1:owner")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Show earlier messages" }));
    expect(screen.getByText("asked 1:owner")).toBeTruthy();
    expect(props.onLoadOlder).not.toHaveBeenCalled();

    // Everything in memory is on screen: the next request asks the server
    fireEvent.click(screen.getByRole("button", { name: "Show earlier messages" }));
    expect(props.onLoadOlder).toHaveBeenCalledTimes(1);
    rerender(<TurnList {...props} cap={4} hasOlder={false} />);
    expect(screen.queryByRole("button", { name: "Show earlier messages" })).toBeNull();
  });
});
