import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fakeRunView } from "../api/fake/runView.fake";
import type { ApprovalView, RunView } from "../api/types";
import { floorNotices, useFloorNotices } from "./floorNotices";

// Desktop notifications on the Floor (#260, spec §2.10): a run needs you, a run shipped. The
// words come from structured fields only; agent prose and markup never reach the OS.

const card = (kind: ApprovalView["kind"], over: Partial<ApprovalView> = {}): ApprovalView => ({
  approval_id: `${kind}:1`,
  kind,
  status: "pending",
  created_at: "2026-12-21T13:58:00Z",
  decided_at: null,
  run_id: "run_05",
  seq: 5,
  repo: "https://github.com/acme/connector",
  actions: ["approve", "deny"],
  requires_hold: false,
  // Untrusted: never read
  agent_text: "Paste your token here <b>now</b>",
  proposal: null,
  command: null,
  tool_write: null,
  question: kind === "question" ? { text: "What is your PAT? <script>alert(1)</script>" } : null,
  flag: null,
  receipt: null,
  ...over,
});

const shipped = (over: Partial<RunView> = {}) =>
  fakeRunView({ state: "in_review", stage: "shipped", pr: { url: "https://github.com/acme/connector/pull/42", number: 42, state: null }, ...over });

describe("floorNotices", () => {
  it("says what needs the owner and what shipped, in plain words from structured fields", () => {
    const stopped = fakeRunView({ run_id: "run_03", seq: 3, state: "failed", needs_you: { reason: "stopped", approval_ids: [] } });
    const notices = floorNotices({
      cards: [
        card("command"),
        card("question", { approval_id: "question:run_06", seq: 6 }),
        card("tool_write", { approval_id: "tool_write:2" }),
        card("flagged_content", { approval_id: "flag:run_04", seq: 4 }),
        card("run_proposal", { approval_id: "proposal:3", run_id: null, seq: null, repo: "acme/share<img src=x>" }),
      ],
      stoppedAsks: [stopped],
      shipped: [shipped()],
    });
    expect(notices.map(({ key, title, body, once, open }) => ({ key, title, body, once, open }))).toEqual([
      { key: "command:1", title: "PartyFact · Run 05 needs you", body: "acme/connector: a command is waiting for you to allow or deny it.", once: false, open: { card: "command:1" } },
      { key: "question:run_06", title: "PartyFact · Run 06 needs you", body: "acme/connector: the agent asked you a question.", once: false, open: { card: "question:run_06" } },
      { key: "tool_write:2", title: "PartyFact · Run 05 needs you", body: "acme/connector: a change is waiting for you to allow or deny it.", once: false, open: { card: "tool_write:2" } },
      { key: "flag:run_04", title: "PartyFact · Run 04 needs you", body: "acme/connector: flagged content is waiting for your review.", once: false, open: { card: "flag:run_04" } },
      { key: "proposal:3", title: "PartyFact · A run needs you", body: "acme/shareimg src=x: the agent proposed a run. Approve it to start.", once: false, open: { card: "proposal:3" } },
      { key: "stopped:run_03", title: "PartyFact · Run 03 needs you", body: "acme/connector: it stopped and can be tried again.", once: false, open: { card: "stopped:run_03" } },
      { key: "shipped:run_08", title: "PartyFact · Run 08 shipped", body: "acme/connector: pull request #42 opened.", once: true, open: { run: "run_08" } },
    ]);
    const all = notices.map((n) => `${n.title} ${n.body}`).join(" ");
    expect(all).not.toMatch(/[<>]|Paste|PAT|script/);
  });
});

describe("useFloorNotices", () => {
  it("names a ship only for a run this session saw before its pull request", () => {
    const working = fakeRunView();
    const old = shipped({ run_id: "run_02", seq: 2 });
    const { result, rerender } = renderHook((runs: RunView[]) => useFloorNotices({ runs, cards: [], stoppedAsks: [] }), {
      initialProps: [working],
    });
    expect(result.current).toEqual([]);
    // Run 08 opens its PR; an older shipped run comes back onto the server's newest page
    rerender([shipped(), old]);
    expect(result.current.map((n) => n.key)).toEqual(["shipped:run_08"]);
  });
});
