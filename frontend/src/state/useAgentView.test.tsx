import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FAKE_TURN_ON_MS } from "../api/fake/agent.fake";
import { useAgentView, type AgentState } from "./useAgentView";
import { useLiveSync, useSession } from "./useSession";

// Floorplan S5 (#223): the Agent sheet's state. Turning the built-in skills on is a background
// publish the view reports only as "turning_on", so the hook reads again until it ends, and
// says so when it ends back at "off" (the publish failed; the view carries no reason).

const NOW = Date.parse("2026-12-21T14:00:00Z");

let agent: AgentState;

function Harness() {
  const session = useSession({ live: true });
  agent = useAgentView(session);
  useLiveSync(session, [agent.slice]);
  return null;
}

async function tick(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function mount(api: FakeApi) {
  render(
    <ApiProvider api={api}>
      <Harness />
    </ApiProvider>
  );
  await tick();
}

const reads = (api: FakeApi) => api.fake.requests.filter((r) => r === "GET /api/agent").length;

describe("useAgentView", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    vi.setSystemTime(NOW);
  });
  afterEach(() => vi.useRealTimers());

  it("reads the agent again while the built-in skills turn on, until they are on", async () => {
    const api = createFakeApi("needsApproval", { now: NOW });
    await mount(api);
    expect(agent.view?.builtin.state).toBe("off");

    await act(async () => {
      expect(await agent.act({ type: "turn_on_builtin" })).toEqual({ ok: true, said: "Turning on built-in skills…" });
    });
    expect(agent.view?.builtin.state).toBe("turning_on");
    const before = reads(api);
    await tick(2_000);
    expect(reads(api)).toBe(before + 1);

    api.fake.advance(FAKE_TURN_ON_MS);
    await tick(2_000);
    expect(agent.view?.builtin.state).toBe("on");
    expect(agent.turnOnFailed).toBe(false);
    await tick(10_000);
    expect(reads(api)).toBe(before + 2);
  });

  it("says the turn-on failed when the built-in skills go from turning on back to off", async () => {
    const api = createFakeApi("needsApproval", { now: NOW });
    await mount(api);
    await act(async () => {
      await agent.act({ type: "turn_on_builtin" });
    });
    // The background publish failed: the backend's vendored status is "failed", the view "off"
    api.fake.world.agent.builtinOnAt = null;
    await tick(2_000);
    expect(agent.view?.builtin.state).toBe("off");
    expect(agent.turnOnFailed).toBe(true);

    await act(async () => {
      await agent.act({ type: "turn_on_builtin" });
    });
    expect(agent.turnOnFailed).toBe(false);
  });

  it("doesn't take a read from before the turn-on for its failure", async () => {
    const api = createFakeApi("needsApproval", { now: NOW });
    const read = api.views.getAgent.bind(api.views);
    const held: Array<() => void> = [];
    let hold = false;
    api.views.getAgent = () => {
      const answer = read();
      return hold ? new Promise((resolve) => held.push(() => resolve(answer))) : answer;
    };
    await mount(api);

    // The pinned-tab poll reads "off" just before the owner turns the built-ins on, and lands
    // while the turn-on's own re-read is still on its way
    hold = true;
    await tick(15_000);
    let done!: Promise<unknown>;
    await act(async () => {
      done = agent.act({ type: "turn_on_builtin" });
      await vi.waitFor(() => expect(held).toHaveLength(2));
    });
    hold = false;
    await act(async () => held[0]());
    await act(async () => {
      held[1]();
      await done;
    });

    expect(agent.view?.builtin.state).toBe("turning_on");
    expect(agent.turnOnFailed).toBe(false);
  });
});
