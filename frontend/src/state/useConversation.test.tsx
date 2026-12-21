import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { useConversation } from "./useConversation";
import { useLiveSync, useSession } from "./useSession";

// Floorplan S2 (#210): the agent panel's one conversation on the in-memory fake. Turns only as
// TurnView; the owner's words show at once and the reply streams in until it is done.

function mount(api: FakeApi, onRender?: (state: ReturnType<typeof useConversation>) => void) {
  const wrapper = ({ children }: { children: ReactNode }) => <ApiProvider api={api}>{children}</ApiProvider>;
  return renderHook(
    () => {
      const session = useSession({ live: true });
      useLiveSync(session, []);
      const state = useConversation(session);
      onRender?.(state);
      return state;
    },
    { wrapper }
  );
}

const advance = (api: FakeApi, ms: number) => act(() => api.fake.advance(ms));

describe("useConversation", () => {
  it("loads the newest page, then older pages oldest first, never doubling a turn", async () => {
    const api = createFakeApi("prShipped");
    // Never "loaded" without the page's turns: the panel would show its empty state for a frame
    // (and take the history's newest reply for a fresh one)
    const loadedEmpty: number[] = [];
    const { result } = mount(api, (s) => s.loaded && s.turns.length === 0 && loadedEmpty.push(1));
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(loadedEmpty).toHaveLength(0);
    expect(result.current.turns).toHaveLength(50);
    expect(result.current.hasOlder).toBe(true);

    await act(() => result.current.loadOlder());
    const ids = result.current.turns.map((t) => t.turn_id);
    expect(ids).toHaveLength(62);
    expect(new Set(ids).size).toBe(62);
    expect(ids[0]).toBe("surf_h01:owner");
    expect(ids.at(-1)).toBe("surf_h31");
    expect(result.current.hasOlder).toBe(false);
  });

  it("shows the owner's message at once, streams the reply with its step label, then takes the server's copy", async () => {
    const api = createFakeApi("runsInFlight");
    const { result } = mount(api);
    await waitFor(() => expect(result.current.loaded).toBe(true));
    const before = result.current.turns.length;

    let sent: Promise<boolean> | undefined;
    let twice: Promise<boolean> | undefined;
    act(() => {
      sent = result.current.send("compare the runs as a table");
      // A second Enter before the next render is still one turn
      twice = result.current.send("compare the runs as a table");
    });
    expect(await twice).toBe(false);
    expect(api.fake.requests.filter((r) => r === "POST /api/a2ui/turn")).toHaveLength(1);
    expect(result.current.turns.at(-1)).toMatchObject({ role: "owner", text: "compare the runs as a table" });
    expect(result.current.busy).toBe(true);
    await act(async () => void (await sent));

    await waitFor(() => expect(result.current.inFlight?.activity).toBe("Reading the runs"));
    // One turn at a time
    expect(await result.current.send("and another")).toBe(false);
    await advance(api, 2400);
    expect(result.current.inFlight?.surface).not.toBeNull();
    expect(result.current.inFlight?.activity).toBeNull();

    await advance(api, 600);
    await waitFor(() => expect(result.current.inFlight).toBeNull());
    expect(result.current.busy).toBe(false);
    expect(result.current.turns).toHaveLength(before + 2);
    expect(result.current.turns.at(-2)?.turn_id).toMatch(/^surf_\d+:owner$/);
    // The finished reply was re-read from the server
    expect(api.fake.requests.filter((r) => r === "GET /api/conversation").length).toBeGreaterThan(1);
  });

  it("says a reply failed, in plain words, and sends the same message again on retry", async () => {
    const api = createFakeApi("errors");
    const { result } = mount(api);
    await waitFor(() => expect(result.current.loaded).toBe(true));

    await act(async () => void (await result.current.send("check the User-Agent")));
    const failed = result.current.turns.at(-1)!;
    expect(failed).toMatchObject({ role: "agent", status: "error", error: "Couldn't finish that reply. Try again." });

    delete api.fake.world.failures["POST /api/a2ui/turn"];
    api.fake.world.dropStreams = false;
    await act(() => result.current.retry(failed.turn_id));
    const owners = result.current.turns.filter((t) => t.text === "check the User-Agent");
    expect(owners).toHaveLength(1);
    await waitFor(() => expect(result.current.inFlight).not.toBeNull());

    // A stream that drops while the server still runs the turn is followed again (no second
    // turn), and only after that keeps failing does the panel say so
    api.fake.world.dropStreams = true;
    const turnId = result.current.inFlight!.turn_id;
    const opened = () => api.fake.requests.filter((r) => r === `STREAM /api/a2ui/stream/${turnId}`).length;
    const before = opened();
    const { result: again } = mount(api);
    await waitFor(() => expect(again.current.turns.at(-1)?.status).toBe("error"));
    expect(again.current.turns.at(-1)?.error).toBe("Lost the connection to this reply. Try again.");
    expect(opened() - before).toBe(3);
    expect(api.fake.requests.filter((r) => r === "POST /api/a2ui/turn")).toHaveLength(2);
    expect(again.current.busy).toBe(false);
  });

  it("starts over when the backend answers with another conversation", async () => {
    const api = createFakeApi("runsInFlight");
    const { result } = mount(api);
    await waitFor(() => expect(result.current.turns).toHaveLength(4));
    // Until #206, a turn sent from the old workstation can make another thread the newest
    const [owner, agent] = api.fake.world.conversation.turns.slice(0, 2);
    api.fake.world.conversation = {
      conversation_id: "conv_other",
      turns: [
        { ...owner, turn_id: "surf_o:owner", text: "from the workstation" },
        { ...agent, turn_id: "surf_o" },
      ],
      scripts: {},
    };
    await act(() => result.current.reload());
    expect(result.current.conversationId).toBe("conv_other");
    expect(result.current.turns.map((t) => t.turn_id)).toEqual(["surf_o:owner", "surf_o"]);
  });

  it("follows a reply that was still streaming when the panel opened", async () => {
    const api = createFakeApi("runsInFlight");
    const first = mount(api);
    await waitFor(() => expect(first.result.current.loaded).toBe(true));
    await act(async () => void (await first.result.current.send("what changed? show me the diff")));
    first.unmount();

    const { result } = mount(api);
    await waitFor(() => expect(result.current.inFlight?.activity).toBe("Reading acme/connector"));
    await advance(api, 2000);
    await waitFor(() => expect(result.current.inFlight).toBeNull());
    expect(result.current.turns.at(-1)).toMatchObject({ role: "agent", status: "done" });
  });
});
