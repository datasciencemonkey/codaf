import { describe, expect, it } from "vitest";
import { createHttpApi } from "../api/client";
import { createFakeBackend } from "../api/fake";
import type { Transport } from "../api/http";
import type { ApprovalView } from "../api/types";
import { decide } from "./approvalDecisions";

// Floorplan S4 (#212, spec §2.8, invariant 8 / D6): every decision is a native REST write through
// `src/api/`, bound to exactly what the card showed: the browser's own sha256 of a command, the
// proposal's ticket hashes, paths and dependencies, a tool write's arguments hash and service.

const NOW = Date.parse("2026-12-21T14:02:00Z");

function rig() {
  const fake = createFakeBackend("needsApproval", { now: NOW });
  const sent: { method: string; path: string; body: unknown }[] = [];
  const transport: Transport = {
    openStream: (url) => fake.transport.openStream(url),
    fetch(input, init) {
      const method = init?.method ?? "GET";
      if (method !== "GET") {
        sent.push({ method, path: input, body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined });
      }
      return fake.transport.fetch(input, init);
    },
  };
  const api = createHttpApi(transport);
  const approval = async (id: string) => {
    const found = (await api.views.listApprovals()).find((a) => a.approval_id === id);
    if (!found) throw new Error(`no ${id}`);
    return found;
  };
  return { api, fake, sent, csrf: fake.world.csrf, approval };
}

const withCommand = (a: ApprovalView, command: string): ApprovalView => ({
  ...a,
  command: { ...a.command!, command },
});

describe("decide", () => {
  it("allows a command with the browser's own sha256 of the text on the card", async () => {
    const { api, sent, csrf, approval, fake } = rig();
    const card = await approval("command:1");

    expect(await decide(api, csrf, { type: "approve", approval: card })).toEqual({ ok: true, verb: "allowed", launched: [] });

    const runId = fake.world.runs[0].run_id;
    expect(sent).toEqual([
      {
        method: "POST",
        path: `/api/runs/${runId}/approvals/1/approve`,
        body: { expected_command_sha256: "d20c97f7d0825f2f93cb4052cd7e62799a2f731d5cecc35b5e6e21910362d940" },
      },
    ]);
  });

  it.each([
    ["does not hash to the view's hash", "git push --force origin main "],
    ["has characters that can't be shown exactly", `git push --force origin${String.fromCodePoint(0x202e)} niam`],
  ])("sends nothing for a command whose text %s", async (_why, shown) => {
    const { api, sent, csrf, approval } = rig();
    const card = withCommand(await approval("command:1"), shown);

    const result = await decide(api, csrf, { type: "approve", approval: card });

    expect(result.ok).toBe(false);
    expect(sent).toEqual([]);
  });

  it("approves a proposal at the hash, paths and dependencies of every run on the card, naming the runs it launched", async () => {
    const { api, sent, csrf, approval, fake } = rig();
    const card = await approval("proposal:3");
    const before = new Set(fake.world.runs.map((r) => r.run_id));

    const result = await decide(api, csrf, { type: "approve", approval: card });
    const launched = fake.world.runs.filter((r) => !before.has(r.run_id)).map((r) => r.run_id);
    expect(launched).toHaveLength(1);
    expect(result).toEqual({ ok: true, verb: "approved", launched });
    expect(sent).toEqual([
      {
        method: "POST",
        path: "/api/proposals/3/approve",
        body: {
          tickets: [{ issue_number: 11, expected_body_hash: "sha256:11", expected_paths: ["share/"], expected_depends_on: [] }],
        },
      },
    ]);
  });

  it("allows a tool write bound to its arguments hash and its service", async () => {
    const { api, sent, csrf, approval } = rig();
    const card = await approval("tool_write:mcp_9");

    expect(await decide(api, csrf, { type: "approve", approval: card })).toEqual({ ok: true, verb: "allowed", launched: [] });
    expect(sent).toEqual([
      {
        method: "POST",
        path: "/api/mcp-approvals/mcp_9/approve",
        body: { expected_args_sha256: "sha256:mcp9", expected_mcp_service: "genie-one" },
      },
    ]);
  });

  it("denies each kind on its own route, with the owner's note for a command", async () => {
    const { api, sent, csrf, approval, fake } = rig();
    for (const id of ["command:2", "proposal:3", "tool_write:mcp_9"]) {
      const result = await decide(api, csrf, { type: "deny", approval: await approval(id), note: "  use a branch  " });
      expect(result).toEqual({ ok: true, verb: "denied", launched: [] });
    }
    const runId = fake.world.runs[0].run_id;
    expect(sent.map((s) => [s.path, s.body])).toEqual([
      [`/api/runs/${runId}/approvals/2/reject`, { note: "use a branch" }],
      ["/api/proposals/3/dismiss", undefined],
      ["/api/mcp-approvals/mcp_9/reject", undefined],
    ]);
  });

  it("answers a question with the text the owner typed", async () => {
    const { api, sent, csrf, approval, fake } = rig();
    const card = await approval(`question:${fake.world.runs[1].run_id}`);

    expect(await decide(api, csrf, { type: "answer", approval: card, text: " read:catalog \n" })).toEqual({
      ok: true,
      verb: "answered",
      launched: [],
    });
    expect(sent).toEqual([
      { method: "POST", path: `/api/runs/${fake.world.runs[1].run_id}/input`, body: { answer: "read:catalog" } },
    ]);
  });

  it("dismisses flagged content bound to the results it showed; newer flags are a 409 in plain words", async () => {
    const { api, sent, csrf, approval, fake } = rig();
    const flagged = fake.world.runs.find((r) => fake.world.flagEvents[r.run_id])!;
    const card = await approval(`flag:${flagged.run_id}`);
    // Newer results arrived after the card was drawn: nothing the owner never saw is dismissed
    fake.world.flagEvents[flagged.run_id] = 4207;
    expect(await decide(api, csrf, { type: "dismiss", approval: card })).toEqual({
      ok: false,
      error: "Newer flagged content arrived since you looked. Review it, then dismiss.",
    });
    const fresh = await approval(card.approval_id);
    expect(await decide(api, csrf, { type: "dismiss", approval: fresh })).toEqual({ ok: true, verb: "dismissed", launched: [] });
    // Already dismissed (another tab, or a lost reply) is a 409 too, and it is done, not newer
    expect(await decide(api, csrf, { type: "dismiss", approval: fresh })).toEqual({ ok: true, verb: "dismissed", launched: [] });
    expect(sent.map((s) => s.body)).toEqual([{ results_event_id: 4204 }, { results_event_id: 4207 }, { results_event_id: 4207 }]);
    expect(sent.every((s) => s.path === `/api/runs/${flagged.run_id}/flags/dismiss`)).toBe(true);
  });

  it("tries a stopped run again, naming the new attempt's run", async () => {
    const { api, sent, csrf, fake } = rig();
    const stopped = (await api.views.listRuns()).runs.find((r) => r.needs_you?.reason === "stopped")!;

    const result = await decide(api, csrf, { type: "retry", run: stopped });
    expect(sent).toEqual([{ method: "POST", path: `/api/runs/${stopped.run_id}/retry`, body: undefined }]);
    expect(fake.world.runs[0].attempt).toBe(2);
    expect(result).toEqual({ ok: true, verb: "retried", launched: [fake.world.runs[0].run_id] });
  });

  it.each([
    [409, "This changed since you read it. Look again, then decide."],
    [404, "This was already decided."],
    [500, "Couldn't approve this run. Try again."],
  ])("says a %i in plain words, never a status code", async (status, words) => {
    const { api, csrf, approval, fake } = rig();
    const card = await approval("proposal:3");
    fake.world.failures["POST /api/proposals/3/approve"] = { status, body: { detail: `HTTP ${status} detail` } };

    expect(await decide(api, csrf, { type: "approve", approval: card })).toEqual({ ok: false, error: words });
  });
});
