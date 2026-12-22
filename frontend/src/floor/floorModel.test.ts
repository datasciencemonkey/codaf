import { describe, expect, it } from "vitest";
import { fakeChatView, fakeRepoSummary, fakeRunView } from "../api/fake/runView.fake";
import type { ApprovalView, RunsView } from "../api/types";
import { floorModel } from "./floorModel";

// The Floor's one definition of its sections (S0, S1). The repo bar and the lanes count what
// those sections draw (#260): a run held for GitHub sits under Working, so it counts there.

const command = (id: string, repo: string): ApprovalView => ({
  approval_id: id,
  kind: "command",
  status: "pending",
  created_at: "2026-12-21T13:58:00Z",
  decided_at: null,
  run_id: "run_05",
  seq: 5,
  repo,
  actions: ["approve", "deny"],
  requires_hold: false,
  agent_text: null,
  proposal: null,
  command: null,
  tool_write: null,
  question: null,
  flag: null,
  receipt: null,
});

describe("floorModel repo counts", () => {
  it("counts a run that needs the owner as needs you, not as working, as the server does (#302)", () => {
    const held = { reason: "connect_github" as const, approval_ids: [] };
    const view: RunsView = {
      runs: [
        fakeRunView({ run_id: "run_05", seq: 5, state: "awaiting_input", needs_you: { reason: "approval", approval_ids: ["command:1"] } }),
        fakeRunView({ run_id: "run_06", seq: 6, state: "queued", stage: "queued", needs_you: held }),
        fakeRunView({ run_id: "run_07", seq: 7, repo: "acme/mcp", state: "queued", stage: "queued", needs_you: held }),
        fakeRunView({ run_id: "run_04", seq: 4, repo: "acme/mcp", state: "failed", needs_you: { reason: "stopped", approval_ids: [] } }),
      ],
      // The server counts every run with a `needs_you` as needs you, held ones included
      repos: [
        fakeRepoSummary({ needs_you: 2, working: 0, shipped: 3 }),
        fakeRepoSummary({ repo: "acme/mcp", repo_url: "https://github.com/acme/mcp", needs_you: 2, working: 0 }),
      ],
      shipped_total: 3,
      shipped_cursor: null,
      archived_total: 0,
    };
    const model = floorModel(view, [command("command:1", "acme/connector"), command("command:2", "acme/connector")]);
    expect(model.working.map((r) => r.seq)).toEqual([5, 6, 7]);
    // acme/connector: run 05 (its two cards are one run's ask, counted once) and the held run
    // 06. acme/mcp: the held run 07 and the stopped run 04. The held runs are still bays under
    // Working, and the chip's number is each repo's unfinished runs
    expect(model.repos.map(({ repo, needs_you, working, shipped, unfinished }) => [repo, needs_you, working, shipped, unfinished])).toEqual([
      ["acme/connector", 2, 0, 3, 2],
      ["acme/mcp", 2, 0, 0, 2],
    ]);
    // A card with no run of its own (a proposal) is counted on its own
    const proposal = floorModel({ ...view, runs: [] }, [{ ...command("run_proposal:1", "acme/connector"), run_id: null }]);
    expect(proposal.repos[0]).toMatchObject({ needs_you: 1, working: 0 });
  });

  it("draws an attempt chain as one row: the newest attempt, with the ones it retried inside it (#293)", () => {
    const first = fakeRunView({ run_id: "run_01", seq: 1, state: "needs_human", needs_you: null, can_cancel: false });
    const second = fakeRunView({ run_id: "run_02", seq: 2, attempt: 2, state: "failed", can_cancel: false, parent_run_id: "run_01" });
    const third = fakeRunView({ run_id: "run_03", seq: 3, attempt: 3, parent_run_id: "run_02" });
    // A relaunch of the same ticket names no parent, and a parent that has left the view is not drawn
    const alone = fakeRunView({ run_id: "run_04", seq: 4, state: "cancelled", can_cancel: false, parent_run_id: "run_gone" });
    const model = floorModel({ runs: [third, alone, second, first], repos: [fakeRepoSummary()], shipped_total: 0, shipped_cursor: null, archived_total: 0 }, []);
    expect([model.working.map((r) => r.seq), model.stopped.map((r) => r.seq)]).toEqual([[3], [4]]);
    expect(model.earlier.get("run_03")?.map((r) => r.seq)).toEqual([2, 1]);
    expect(model.earlier.get("run_04")).toBeUndefined();
    // The retry route leaves the parent needs_human with nothing waiting (#260): not Working, no ask
    expect(model.waiting).toEqual([]);
    // The repo's bays are counted as the sections draw them: one for the chain
    expect(model.repos[0]).toMatchObject({ working: 1, unfinished: 1 });
  });

  it("keeps a run whose chat is open under Working when it left no PR: its worker is still up (#316)", () => {
    const open = fakeRunView({ run_id: "run_45", seq: 45, state: "done", stage: "working", can_cancel: false, chat: fakeChatView() });
    const closed = { ...open, run_id: "run_46", seq: 46, chat: fakeChatView({ state: "closed" }) };
    const model = floorModel({ runs: [open, closed], repos: [fakeRepoSummary()], shipped_total: 0, shipped_cursor: null, archived_total: 0 }, []);
    expect([model.working.map((r) => r.seq), model.stopped.map((r) => r.seq)]).toEqual([[45], [46]]);
    // Up, but waiting for the owner: not counted as working until its worker replies
    expect(model.chatting).toBe(1);
    // Live, a chat that left no changes reads needs_human, so the backend says "stopped": it is
    // still no stopped run to try again (Try again is refused until it closes)
    const live = floorModel({ runs: [{ ...open, state: "needs_human", needs_you: { reason: "stopped", approval_ids: [] } }], repos: [fakeRepoSummary()], shipped_total: 0, shipped_cursor: null, archived_total: 0 }, []);
    expect([live.stoppedAsks, live.held, live.waiting, live.working.map((r) => r.seq), live.repos[0].needs_you]).toEqual([[], [], [], [45], 0]);
    expect(floorModel({ runs: [{ ...open, chat: fakeChatView({ worker_busy: true }) }], repos: [], shipped_total: 0, shipped_cursor: null, archived_total: 0 }, []).chatting).toBe(0);
  });
});
