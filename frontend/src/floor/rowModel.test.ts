import { describe, expect, it } from "vitest";
import { FAKE_NOW, fakeRunView } from "../api/fake/runView.fake";
import type { ApprovalView } from "../api/types";
import type { Receipt } from "../state/useApprovals";
import { askRow, receiptRow, runRow, stoppedAskRow, type RowModel } from "./rowModel";

// #293: one row anatomy for every list of runs. Each source fills the same seven slots (number,
// glyph, repo · what, state, links, time, actions); a section differs only in which it fills.

const SLOTS: (keyof RowModel)[] = ["actions", "agentWritten", "density", "glyph", "links", "repo", "seq", "state", "time", "what"];

const ended = "2026-12-21T13:00:00Z";

describe("the row model", () => {
  it("fills the same slots for every kind of row", () => {
    const rows = [
      runRow(fakeRunView(), "working", { now: FAKE_NOW }),
      runRow(fakeRunView({ state: "in_review", stage: "shipped" }), "shipped", { now: FAKE_NOW }),
      runRow(fakeRunView({ state: "failed" }), "stopped", { now: FAKE_NOW }),
      runRow(fakeRunView({ state: "done", stage: "shipped", archived_at: ended }), "archived", { now: FAKE_NOW }),
      stoppedAskRow(fakeRunView({ state: "failed" })),
      askRow({ kind: "command", seq: 5, repo: "acme/connector", created_at: ended } as ApprovalView),
      receiptRow({ key: "a1", verb: "allowed", at: FAKE_NOW, seq: 5, subject: "git push", agentWritten: true, createdAt: ended, launched: [] } as Receipt),
    ];
    for (const row of rows) expect(Object.keys(row).sort()).toEqual(SLOTS);
  });

  it("a working run: the conveyor, its track, its places and Cancel, on two lines", () => {
    const row = runRow(fakeRunView({ last_event_at: ended }), "working", { now: Date.parse(ended) + 2_000 });
    expect(row).toMatchObject({
      density: "open",
      seq: 8,
      glyph: { kind: "belt", belt: { station: 2, moving: true } },
      repo: "acme/connector",
      what: "check the User-Agent",
      agentWritten: true,
      state: { kind: "track" },
      links: ["places"],
      time: { at: ended, label: null, as: "relative" },
      actions: ["cancel"],
    });
    // A run that is not working carries its state mark instead, and a lane leaves the repo off
    const queued = runRow(fakeRunView({ state: "queued", stage: "queued" }), "working", { now: FAKE_NOW, showRepo: false });
    expect(queued.glyph).toEqual({ kind: "mark", mark: "queued", word: "Queued" });
    expect(queued.repo).toBeNull();
  });

  it("a shipped run: one line, its output, no state word (the section says it)", () => {
    const run = fakeRunView({ state: "in_review", stage: "shipped", ended_at: ended, can_cancel: false, title: "User-Agent check" });
    expect(runRow(run, "shipped", { now: FAKE_NOW })).toMatchObject({
      density: "line",
      glyph: { kind: "mark", mark: "shipped", word: "Shipped" },
      what: "User-Agent check",
      state: null,
      links: ["output"],
      time: { at: ended, label: null },
      actions: [],
    });
    // The chain is one row (#293): a later attempt says which try shipped
    expect(runRow({ ...run, attempt: 2 }, "shipped", { now: FAKE_NOW }).state).toEqual({ kind: "word", word: "2nd try" });
  });

  it("a stopped run: one line, where it stopped in words, and Try again when it can", () => {
    const run = fakeRunView({ state: "failed", stage: "working", ended_at: ended, can_cancel: false, can_retry: true });
    expect(runRow(run, "stopped", { now: FAKE_NOW })).toMatchObject({
      density: "line",
      glyph: { kind: "mark", mark: "stopped" },
      state: { kind: "word", word: "Stopped at Working" },
      links: [],
      actions: ["retry"],
    });
  });

  it("an archived run: when it was archived, its state in a word, Restore and Delete", () => {
    const run = fakeRunView({ state: "needs_human", stage: "working", archived_at: ended, can_cancel: false, chain_run_ids: ["a", "b"] });
    expect(runRow(run, "archived", { now: FAKE_NOW })).toMatchObject({
      density: "open",
      // An archived run waits for nothing
      glyph: { kind: "mark", mark: "stopped", word: "Stopped" },
      state: { kind: "word", word: "Stopped · 2 attempts" },
      links: ["output"],
      time: { at: ended, label: "Archived" },
      actions: ["restore", "delete"],
    });
  });

  it("Needs you: the waiting ring, the repo and the ask; a receipt says the decision as its state", () => {
    expect(askRow({ kind: "command", seq: 5, repo: "https://github.com/acme/connector", created_at: ended } as ApprovalView)).toMatchObject({
      density: "open",
      seq: 5,
      glyph: { kind: "mark", mark: "waiting", word: "Waiting for you" },
      repo: "acme/connector",
      what: "Allow this command?",
      agentWritten: false,
      state: null,
      time: { at: ended },
    });
    expect(stoppedAskRow(fakeRunView({ state: "failed", ended_at: ended }))).toMatchObject({ repo: "acme/connector", what: "Run stopped", time: { at: ended } });
    const receipt = { key: "a1", verb: "denied", at: Date.parse(ended), seq: null, subject: "rm -rf /", agentWritten: true, createdAt: ended, launched: [] } as Receipt;
    expect(receiptRow(receipt)).toMatchObject({
      density: "line",
      seq: null,
      glyph: { kind: "decision", denied: true },
      what: "rm -rf /",
      agentWritten: true,
      state: { kind: "word", word: "Denied" },
      time: { at: new Date(ended).toISOString(), as: "clock" },
    });
  });
});
