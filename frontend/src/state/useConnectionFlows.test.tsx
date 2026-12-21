import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { EXPIRED_NOTE } from "../floor/connectionsText";
import { useConnectionFlows, type ConnectionFlows } from "./useConnectionFlows";
import { useConnectionsView } from "./useConnectionsView";
import { useLiveSync, useSession } from "./useSession";

// Floorplan S3 (#211): both device flows on the fake backend, through the real client. The
// clock is faked so GitHub's poll interval and the codes' expiry are exact.

const NOW = Date.parse("2026-12-21T14:00:00Z");

let flows: ConnectionFlows;
let viewGithub: () => string | undefined;

function Harness() {
  const session = useSession({ live: true });
  const connections = useConnectionsView(session);
  useLiveSync(session, [connections.slice]);
  flows = useConnectionFlows(session, connections);
  viewGithub = () => connections.view?.github.state;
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

const count = (api: FakeApi, request: string) => api.fake.requests.filter((r) => r === request).length;

describe("useConnectionFlows", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
    vi.setSystemTime(NOW);
  });
  afterEach(() => vi.useRealTimers());

  it("shows the GitHub code at once, polls on GitHub's interval, and reveals the login from the poll reply", async () => {
    const api = createFakeApi("firstRun", { now: NOW });
    await mount(api);
    act(() => flows.startGitHub());
    await tick();
    expect(flows.github).toMatchObject({ state: "pending", flow: { user_code: "C461-CF3C", step: "waiting" } });
    expect(flows.github?.flow?.expires_at).toBe("2026-12-21T14:15:00.000Z");
    expect(flows.announcement).toContain("C 4 6 1 - C F 3 C");

    await tick(1_999);
    expect(count(api, "POST /api/github/auth/poll")).toBe(0);
    await tick(1);
    expect(count(api, "POST /api/github/auth/poll")).toBe(1);
    expect(flows.github?.state).toBe("pending");

    const reads = { connections: count(api, "GET /api/connections"), floor: count(api, "GET /api/floor") };
    await tick(2_000);
    expect(flows.github).toMatchObject({ state: "connected", login: "partner-dev", flow: null, error: null });
    expect(flows.announcement).toBe("GitHub connected as partner-dev.");
    // Only the Connections view is read again, so nothing slower holds up the reveal
    expect(count(api, "GET /api/connections")).toBe(reads.connections + 1);
    expect(count(api, "GET /api/floor")).toBe(reads.floor);
    expect(viewGithub()).toBe("connected");
    await tick(10_000);
    expect(count(api, "POST /api/github/auth/poll")).toBe(2);
  });

  it("checks GitHub at once when the owner comes back to the tab, but never sooner than the interval", async () => {
    const api = createFakeApi("firstRun", { now: NOW });
    await mount(api);
    act(() => flows.startGitHub());
    await tick();
    const back = async () => {
      await act(async () => {
        document.dispatchEvent(new Event("visibilitychange"));
        await Promise.resolve();
      });
      await tick();
    };
    await back();
    expect(count(api, "POST /api/github/auth/poll")).toBe(0);
    // A background tab's timers are throttled: the clock moves on without the poll firing
    vi.setSystemTime(NOW + 30_000);
    await back();
    expect(count(api, "POST /api/github/auth/poll")).toBe(1);
  });

  it("keeps polling through a GitHub blip and says so plainly when the owner declines", async () => {
    const api = createFakeApi("firstRun", { now: NOW });
    await mount(api);
    act(() => flows.startGitHub());
    await tick();
    api.fake.world.failures["POST /api/github/auth/poll"] = { status: 502, body: { detail: "Could not reach GitHub" } };
    await tick(2_000);
    expect(flows.github).toMatchObject({ state: "pending", error: null });
    api.fake.world.failures["POST /api/github/auth/poll"] = {
      status: 400,
      body: { detail: "GitHub device flow error: access_denied" },
    };
    await tick(2_000);
    expect(flows.github).toMatchObject({ state: "disconnected", flow: null, restart: true });
    expect(flows.github?.error).toBe("You declined on GitHub. Start again to connect.");
    await tick(10_000);
    expect(count(api, "POST /api/github/auth/poll")).toBe(2);
  });

  it("shows GitHub connected when a poll or a start finds it already is (a lost reply, or connected in another tab)", async () => {
    const api = createFakeApi("firstRun", { now: NOW });
    await mount(api);
    act(() => flows.startGitHub());
    await tick();
    // The vault's answer once it holds a token (backend/codaf/github/vault.py)
    api.fake.world.github.login = "partner-dev";
    api.fake.world.failures["POST /api/github/auth/poll"] = {
      status: 400,
      body: { detail: "GitHub session is already authenticated; clear it first" },
    };
    await tick(2_000);
    expect(flows.github).toMatchObject({ state: "connected", login: "partner-dev", flow: null, error: null });
    act(() => flows.disconnectGitHub());
    await tick();
    expect(flows.github?.state).toBe("disconnected");

    // A start from a stale view: the vault already holds a token, so the route answers 409 (#220)
    api.fake.world.github.login = "partner-dev";
    const reads = count(api, "GET /api/connections");
    act(() => flows.startGitHub());
    await tick();
    expect(flows.github).toMatchObject({ state: "connected", login: "partner-dev", flow: null, error: null });
    expect(flows.announcement).toBe("GitHub connected.");
    expect(count(api, "GET /api/connections")).toBe(reads + 1);
  });

  it("picks up flows already in progress, ends each at its expiry, and never brings back a cancelled one", async () => {
    const api = createFakeApi("connecting", { now: NOW });
    api.fake.world.github.pollsUntilAuth = 1_000;
    await mount(api);
    expect(flows.databricks?.flow).toMatchObject({ user_code: "QWRT-7XKD", step: "enter_confirmation" });
    expect(flows.github?.flow).toMatchObject({ user_code: "C461-CF3C", step: "waiting" });

    act(() => flows.cancelGitHub());
    await tick(5_000);
    expect(flows.github).toMatchObject({ state: "disconnected", flow: null, error: null });
    expect(count(api, "POST /api/github/auth/poll")).toBe(0);

    await tick(10 * 60_000);
    expect(flows.databricks).toMatchObject({ flow: null, error: EXPIRED_NOTE, restart: true });
    expect(flows.github?.flow).toBeNull();
  });

  it("signs in with the confirmation code: no request for an empty code, tries left for a wrong one", async () => {
    const api = createFakeApi("firstRun", { now: NOW });
    await mount(api);
    act(() => flows.startDatabricks());
    await tick();
    expect(flows.databricks?.flow).toMatchObject({ user_code: "QWRT-7XKD", step: "enter_confirmation" });
    expect(flows.databricks?.flow?.expires_at).toBe("2026-12-21T14:10:00.000Z");

    act(() => flows.confirmDatabricks("  "));
    expect(flows.databricks?.error).toBe("Enter the confirmation code.");
    expect(count(api, "POST /api/auth/secure-code/confirm")).toBe(0);

    act(() => flows.confirmDatabricks("NOPE-0000"));
    await tick();
    expect(flows.databricks).toMatchObject({ error: "That code didn't match. 2 tries left.", busy: null });
    expect(flows.databricks?.flow).not.toBeNull();

    act(() => flows.confirmDatabricks("AB12-CD34"));
    await tick();
    expect(flows.databricks).toMatchObject({ flow: null, error: null, background: { state: "on" } });
    expect(flows.announcement).toMatch(/^Signed in\. Runs keep going until /);
  });

  it("signs out and disconnects, then reads the Connections view again", async () => {
    const api = createFakeApi("runsInFlight", { now: NOW });
    await mount(api);
    expect([flows.databricks?.background.state, flows.github?.state]).toEqual(["on", "connected"]);
    act(() => flows.disconnectGitHub());
    expect(flows.github?.busy).toBe("disconnect");
    await tick();
    act(() => flows.signOutDatabricks());
    await tick();
    expect([flows.databricks?.background.state, flows.github?.state]).toEqual(["off", "disconnected"]);
    expect([flows.databricks?.busy, flows.github?.busy]).toEqual([null, null]);
  });
});
