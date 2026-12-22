import { describe, expect, it } from "vitest";
import { mutatingHeaders } from "../http";
import { createFakeApi, SCENARIOS } from "./index";

const NOW = Date.parse("2026-12-21T14:00:00Z");

describe("the fake backend (Floorplan spec §7.3)", () => {
  it("serves a complete session for every scenario through the real client", async () => {
    for (const name of SCENARIOS) {
      const api = createFakeApi(name, { now: NOW });
      const me = await api.session.me();
      expect(me.ok && me.data?.csrfToken, name).toBe("fake-csrf");
      const reads = await Promise.all([
        api.connections.authStatus(),
        api.connections.githubStatus(),
        api.connections.secureCode.status(),
        api.attention.list(),
        api.runs.listFactories(),
        api.runs.workerStatus(),
        api.conversation.list(),
        api.preferences.list(),
      ]);
      expect(reads.every((r) => r !== null && ("status" in r ? r.status === 200 : true)), name).toBe(true);
      const runs = await api.runs.list();
      expect(runs.status, name).toBe(name === "errors" ? 503 : 200);
    }
  });

  it("names each approval's repo from the scenario's own factories, never a placeholder (#269)", async () => {
    for (const name of SCENARIOS) {
      const api = createFakeApi(name, { now: NOW });
      const repos = new Set(api.fake.world.factories.map((f) => f.config.repo));
      for (const a of await api.views.listApprovals()) {
        for (const repo of [a.repo, ...(a.proposal?.runs.map((r) => r.repo) ?? [])]) {
          if (repo !== null) expect(repos.has(repo), `${name} ${a.approval_id}: ${repo}`).toBe(true);
        }
      }
    }
  });

  /** The firstRun install signed in to Databricks only: the owner asks, then starts the run. */
  async function startFirstRun() {
    const api = createFakeApi("firstRun", { now: NOW });
    api.fake.world.secureCode = { state: "signed_in", renewsUntil: Math.floor(NOW / 1000) + 20 * 3600, flowId: null };
    await api.conversation.sendOwnerTurn("validate acme/connector: check the User-Agent", null, "fake-csrf");
    const proposal = api.fake.world.attention.find((i) => i.kind === "proposed_run")!;
    expect((await api.attention.approveProposal(proposal.intake_id!, [], "fake-csrf")).ok).toBe(true);
    return api;
  }

  it("holds an approved run queued while GitHub is disconnected, as the live worker does (#258, #269)", async () => {
    const api = await startFirstRun();
    api.fake.advance(30_000);
    const [run] = (await api.views.listRuns()).runs;
    expect([run.state, run.needs_you?.reason]).toEqual(["queued", "connect_github"]);

    api.fake.world.github.login = "partner-dev";
    api.fake.advance(10_000);
    expect((await api.views.getRun(run.run_id)).state).not.toBe("queued");
  });

  it("holds a queued run for the sign-in, signed out or in the sign-in's last hours, as Gate #6 does (#272, #278)", async () => {
    const api = createFakeApi("runsInFlight", { now: NOW });
    const queued = () => api.views.getRun("run_10conn");
    const sc = api.fake.world.secureCode;
    // Four hours is a run's wall clock: with less left, the worker holds it
    api.fake.world.secureCode = { ...sc, renewsUntil: Math.floor(NOW / 1000) + 3 * 3600 };
    expect((await queued()).needs_you?.reason).toBe("sign_in");
    api.fake.advance(20_000);
    expect((await queued()).state).toBe("queued");

    api.fake.world.secureCode = { ...sc, renewsUntil: Math.floor(api.fake.world.now / 1000) + 24 * 3600 };
    expect((await queued()).needs_you).toBeNull();
    api.fake.advance(20_000);
    expect((await queued()).state).not.toBe("queued");
  });

  it("numbers runs as the live Floor does: the first run on an install is bay 1, a retry the next (#269)", async () => {
    const api = await startFirstRun();
    expect((await api.views.listRuns()).runs.map((r) => r.seq)).toEqual([1]);

    const inFlight = createFakeApi("needsApproval", { now: NOW });
    const top = Math.max(...(await inFlight.views.listRuns()).runs.map((r) => r.seq));
    const retry = await inFlight.runs.retry("run_03mcp", "fake-csrf");
    expect((await inFlight.views.getRun(retry.ok && retry.data ? retry.data.run_id : "")).seq).toBe(top + 1);
  });

  it("gives a queued run an empty feed: no Sandbox has started, so nothing has run (#269)", async () => {
    for (const name of SCENARIOS) {
      const world = createFakeApi(name, { now: NOW }).fake.world;
      for (const run of world.runs.filter((r) => r.state === "queued")) {
        const kinds = run.events.map((e) => (JSON.parse(e) as { type: string }).type);
        expect(kinds.filter((k) => k !== "run_retried"), `${name} ${run.run_id}`).toEqual([]);
      }
    }
  });

  it("moves runsInFlight along when advanced: states change, the stream emits, a PR lands", async () => {
    const api = createFakeApi("runsInFlight", { now: NOW });
    const working = (await api.runs.list()).data!.find((r) => r.state === "running")!;
    const stream = api.runs.openStream(working.run_id)!;
    const lines: string[] = [];
    let ended: string | null = null;
    stream.addEventListener("run_event", (e) => lines.push(String((e as MessageEvent).data)));
    stream.addEventListener("end", (e) => (ended = String((e as MessageEvent).data)));
    await Promise.resolve();
    const backlog = lines.length;
    expect(backlog).toBeGreaterThan(0);

    api.fake.advance(10_000);
    expect(lines.length).toBeGreaterThan(backlog);
    api.fake.advance(15_000);
    const after = (await api.runs.list()).data!.find((r) => r.run_id === working.run_id)!;
    expect(after.state).toBe("in_review");
    expect(after.pr_url).toMatch(/\/pull\/42$/);
    expect(ended).toContain('"state":"in_review"');
  });

  it("checks the CSRF token on writes, like the real middleware", async () => {
    const api = createFakeApi("needsApproval", { now: NOW });
    // On the transport: the client itself re-reads /api/me after a CSRF refusal (#336)
    const refused = await api.http.transport.fetch("/api/worker/pause", {
      method: "POST",
      headers: mutatingHeaders("wrong"),
    });
    expect(refused.status).toBe(403);
    const reply = await api.runs.setWorkerPaused(true, "fake-csrf");
    expect(reply.ok && reply.data).toEqual({ paused: true });
  });

  it("completes the connecting scenario's GitHub and Databricks device flows", async () => {
    const api = createFakeApi("connecting", { now: NOW });
    const gh = await api.connections.startGitHubLogin("fake-csrf");
    const flowId = gh.ok ? gh.data!.flow_id : "";
    const first = await api.connections.pollGitHubLogin(flowId, "fake-csrf");
    expect(first.ok && first.data?.status).toBe("pending");
    const second = await api.connections.pollGitHubLogin(flowId, "fake-csrf");
    expect(second.ok && second.data).toEqual({ status: "authenticated", login: "partner-dev" });

    const sc = api.connections.secureCode;
    const flow = await sc.start();
    expect(flow.ok).toBe(true);
    const signedIn = await sc.confirm(flow.ok ? flow.value.flowId : "", "AB12-CD34");
    expect(signedIn.ok && signedIn.value.state).toBe("signed_in");
  });

  it("starts connecting with both device flows mid-flight; a wrong code uses a try; advancing expires them", async () => {
    const api = createFakeApi("connecting", { now: NOW });
    const view = await api.views.getConnections();
    expect(view.github).toMatchObject({ state: "pending", flow: { user_code: "C461-CF3C", step: "waiting" } });
    expect(view.databricks.flow).toMatchObject({ user_code: "QWRT-7XKD", step: "enter_confirmation" });
    const sc = api.connections.secureCode;
    const wrong = await sc.confirm(view.databricks.flow!.flow_id, "NOPE-0000");
    expect(wrong.ok ? null : wrong.error).toMatchObject({ code: "invalid_confirmation_code", triesLeft: 2 });

    api.fake.advance(16 * 60_000);
    const poll = await api.connections.pollGitHubLogin(view.github.flow!.flow_id, "fake-csrf");
    expect(poll.ok ? null : poll.error).toBe("GitHub device flow error: expired_token");
    const late = await sc.confirm(view.databricks.flow!.flow_id, "AB12-CD34");
    expect(late.ok ? null : late.error).toMatchObject({ code: "flow_expired", restart: true });
    const after = await api.views.getConnections();
    expect([after.github.state, after.github.flow, after.databricks.flow]).toEqual(["disconnected", null, null]);
  });

  it("fails where the errors scenario says: a turn, a decided approval, a dropped stream", async () => {
    const api = createFakeApi("errors", { now: NOW });
    const turn = await api.conversation.sendTurn(
      { mode: "plan_coding", prompt: "validate acme/connector", factory_id: null, conversation_id: null },
      "fake-csrf"
    );
    expect(turn.ok ? null : turn.error).toBe("Couldn't finish that reply. Try again.");
    const approve = await api.attention.approveProposal(3, [], "fake-csrf");
    expect(approve.status).toBe(409);
    const stream = api.runs.openStream("run_08conn")!;
    let dropped = false;
    stream.onerror = () => (dropped = true);
    await Promise.resolve();
    expect(dropped).toBe(true);
  });
});
