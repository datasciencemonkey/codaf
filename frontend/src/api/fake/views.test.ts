import { describe, expect, it } from "vitest";
import contract from "../../../../shared/openapi.json";
import { createFakeApi, SCENARIOS } from "./index";

// Director, #201: the fakes are validated against the contract, so they cannot drift from the
// backend's views. Every scenario's six views are checked against shared/openapi.json as served
// (the fake's real HTTP replies), at the start and after the clock has moved the runs along.
// A required key may be missing only when null is allowed for it: that is the additive change a
// be- PR may land without touching the frontend (#204). `satisfies` against the generated types
// catches a missing key at compile time until the next `npm run api:gen`.

type Schema = Record<string, unknown>;
const schemas = (contract as { components: { schemas: Record<string, Schema> } }).components.schemas;

function acceptsNull(schema: Schema | undefined): boolean {
  if (!schema) return false;
  if (schema.type === "null") return true;
  return Array.isArray(schema.anyOf) && (schema.anyOf as Schema[]).some(acceptsNull);
}

/** The JSON Schema keywords the view models use; every failure as "path: why". */
function check(value: unknown, schema: Schema, path: string, out: string[]): void {
  if (typeof schema.$ref === "string") {
    return check(value, schemas[schema.$ref.split("/").pop()!], path, out);
  }
  if (Array.isArray(schema.anyOf)) {
    const ok = (schema.anyOf as Schema[]).some((s) => {
      const errs: string[] = [];
      check(value, s, path, errs);
      return errs.length === 0;
    });
    if (!ok) out.push(`${path}: matches none of anyOf (${JSON.stringify(value)?.slice(0, 60)})`);
    return;
  }
  if (Array.isArray(schema.enum) && !schema.enum.includes(value)) {
    out.push(`${path}: ${JSON.stringify(value)} not in ${JSON.stringify(schema.enum)}`);
    return;
  }
  const type = schema.type;
  const isObject = (v: unknown) => typeof v === "object" && v !== null && !Array.isArray(v);
  const fits: Record<string, (v: unknown) => boolean> = {
    null: (v) => v === null,
    string: (v) => typeof v === "string",
    integer: (v) => Number.isInteger(v),
    number: (v) => typeof v === "number",
    boolean: (v) => typeof v === "boolean",
    array: Array.isArray,
    object: isObject,
  };
  if (typeof type === "string" && !fits[type]?.(value)) {
    out.push(`${path}: expected ${type}, got ${JSON.stringify(value)?.slice(0, 60)}`);
    return;
  }
  if (type === "array" && schema.items) {
    (value as unknown[]).forEach((v, i) => check(v, schema.items as Schema, `${path}[${i}]`, out));
  }
  if (type === "object") {
    const obj = value as Record<string, unknown>;
    const props = (schema.properties ?? {}) as Record<string, Schema>;
    for (const key of (schema.required ?? []) as string[]) {
      if (!(key in obj) && !acceptsNull(props[key])) out.push(`${path}.${key}: required`);
    }
    if (schema.additionalProperties === false) {
      for (const key of Object.keys(obj)) if (!(key in props)) out.push(`${path}.${key}: not in the contract`);
    }
    for (const [key, sub] of Object.entries(props)) if (key in obj) check(obj[key], sub, `${path}.${key}`, out);
  }
}

describe("the fake's Floorplan views", () => {
  it("match shared/openapi.json in every scenario, before and after the clock moves", async () => {
    const failures: string[] = [];
    for (const name of SCENARIOS) {
      const api = createFakeApi(name, { now: Date.parse("2026-12-21T14:00:00Z") });
      for (const moment of ["start", "after 30 s"]) {
        if (moment !== "start") api.fake.advance(30_000);
        const at = `${name} (${moment})`;
        if (name !== "errors") {
          const runs = await api.views.listRuns();
          check(runs, schemas.RunsView, `${at} RunsView`, failures);
          if (runs.runs[0]) check(await api.views.getRun(runs.runs[0].run_id), schemas.RunView, `${at} RunView`, failures);
          check(await api.views.listArchivedRuns(), schemas.ArchivedRunsView, `${at} ArchivedRunsView`, failures);
          check(await api.views.getFloorStats({ utcOffsetMinutes: -300 }), schemas.FloorStatsView, `${at} FloorStatsView`, failures);
        }
        const approvals = await api.views.listApprovals();
        approvals.forEach((a, i) => check(a, schemas.ApprovalView, `${at} ApprovalView[${i}]`, failures));
        check(await api.views.getConnections(), schemas.ConnectionsView, `${at} ConnectionsView`, failures);
        check(await api.views.getAgent(), schemas.AgentView, `${at} AgentView`, failures);
        check(await api.views.getConversation(), schemas.ConversationView, `${at} ConversationView`, failures);
        const earlier = await api.views.listEarlierConversations();
        check(earlier, schemas.EarlierConversationsView, `${at} EarlierConversationsView`, failures);
        for (const c of earlier.conversations) {
          check(await api.views.getEarlierConversation(c.conversation_id), schemas.ConversationView, `${at} earlier ${c.conversation_id}`, failures);
        }
      }
    }
    // #349: Open terminal's `RunView.terminal` runs ahead of the contract until #354 adds it.
    // Delete this filter when `npm run api:gen` brings it in.
    expect(failures.filter((f) => !f.endsWith(".terminal: not in the contract"))).toEqual([]);
  });

  it("counts the floor stats from the same runs as the Floor: the sections now, and shipped on each of the asker's last seven days (#320)", async () => {
    // 15:00 UTC on the 22nd. statusWeek ships 2, 4, 1, 3, 5, 2 and then 3 today, on the test's own clock
    const now = new Date(2026, 11, 22, 15, 0, 0).getTime();
    const api = createFakeApi("statusWeek", { now });
    const offset = 0 - new Date(now).getTimezoneOffset();
    const stats = await api.views.getFloorStats({ utcOffsetMinutes: offset });
    const floor = await api.views.listRuns();
    expect(stats.done_per_day.map((d) => d.done)).toEqual([2, 4, 1, 3, 5, 2, 3]);
    expect([stats.done_per_day[6].day, stats.done_today, stats.utc_offset_minutes]).toEqual(["2026-12-22", 3, offset]);
    expect(stats.repos.map((r) => [r.repo, r.in_work, r.needs_you, r.done_today])).toEqual(
      [...floor.repos]
        .sort((a, b) => a.repo.localeCompare(b.repo))
        .map((r) => [r.repo, r.working, r.needs_you, stats.repos.find((s) => s.repo === r.repo)?.done_per_day[6].done])
    );
    expect(stats.in_work).toBe(floor.repos.reduce((n, r) => n + r.working, 0));
    // As live: a pull request closed without merging is not done, so its day loses it
    api.fake.world.runs.find((r) => r.pr_url && r.state === "in_review")!.state = "closed_unmerged";
    expect((await api.views.getFloorStats({ utcOffsetMinutes: offset })).done_per_day.reduce((n, d) => n + d.done, 0)).toBe(19);
  });

  it("answers Close and Message the worker, and streams the chat's frames, as the contract says (#312)", async () => {
    const failures: string[] = [];
    const FRAMES: Record<string, string> = { pr_updated: "PrUpdatedView", chat_closed: "ChatClosedView", worker_message: "WorkerMessageView", worker_reply: "WorkerReplyView" };
    const api = createFakeApi("chatOpen", { now: Date.parse("2026-12-21T14:00:00Z") });
    const frames: string[] = [];
    const listen = (runId: string) => {
      const es = api.views.openRunStream(runId)!;
      for (const [event, schema] of Object.entries(FRAMES)) {
        es.addEventListener(event, (ev) => {
          frames.push(event);
          check(JSON.parse(String((ev as MessageEvent).data)), schemas[schema], `${runId} ${event}`, failures);
        });
      }
    };
    const runs = (await api.views.listRuns()).runs;
    const open = runs.filter((r) => r.chat?.state === "open");
    for (const r of runs) listen(r.run_id);
    await Promise.resolve();
    for (const r of open) {
      const sent = await api.runs.messageWorker(r.run_id, "One more test, please.", "fake-csrf");
      if (sent.ok) check(sent.data, schemas.WorkerMessageView, `${r.run_id} message`, failures);
    }
    api.fake.advance(30_000);
    for (const r of open) {
      const closed = await api.runs.closeChat(r.run_id, "fake-csrf", true);
      expect(closed.ok, r.run_id).toBe(true);
      if (closed.ok) check(closed.data, schemas.CloseRunReply, `${r.run_id} close`, failures);
    }
    api.fake.advance(30_000);
    expect(failures).toEqual([]);
    expect(new Set(frames)).toEqual(new Set(Object.keys(FRAMES)));
  });

  it("serves the errors scenario's failed run list as an ApiError the Floor can word", async () => {
    const api = createFakeApi("errors");
    await expect(api.views.listRuns()).rejects.toMatchObject({
      name: "ApiError",
      status: 503,
      transient: true,
      message: "The run store is not answering.",
    });
  });
});
