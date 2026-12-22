import { describe, expect, it } from "vitest";
import { FAKE_NOW, fakeChatView, fakeRunView } from "../api/fake/runView.fake";
import type { ApprovalView } from "../api/types";
import type { Receipt } from "../state/useApprovals";
import { askRow, receiptRow, runRow, stoppedAskRow } from "./rowModel";

// #293: one row anatomy for every list of runs. Each source fills the same seven slots (number,
// glyph, repo · what, state, links, time, actions); a section differs only in which it fills.

const ended = "2026-12-21T13:00:00Z";

describe("the row model", () => {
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
    // While PartyFact can't be reached the Floor cannot know the run still works: the belt holds
    expect(runRow(fakeRunView(), "working", { now: FAKE_NOW, unreachable: true }).glyph).toMatchObject({ kind: "belt", belt: { moving: false } });
  });

  it("a queued run the Gate holds: the action that lifts the hold, when there is one (#302)", () => {
    const held = (check: string, github?: "not_set_up") =>
      runRow(fakeRunView({ state: "queued", stage: "queued", held_reason: { check: check as never, caption: "…" } }), "working", { now: FAKE_NOW, github }).actions;
    expect(held("auth_runway")).toEqual(["sign_in", "cancel"]);
    expect(held("connect_github")).toEqual(["connect_github", "cancel"]);
    // The owner can't connect a GitHub this install has no client for
    expect(held("connect_github", "not_set_up")).toEqual(["cancel"]);
    expect(held("paused")).toEqual(["resume", "cancel"]);
    // Every other check waits on something the owner cannot press
    expect(held("file_overlap")).toEqual(["cancel"]);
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
    // Only a bay under Working carries the conveyor, whatever the state
    expect(runRow({ ...run, state: "publishing", stage: "publishing" }, "shipped", { now: FAKE_NOW }).glyph.kind).toBe("mark");
  });

  it("an open chat (#316): its words for a state, the chat's links and Close on a second line, the working mark while it replies", () => {
    const pr = { url: "https://github.com/acme/connector/pull/44", number: 44, state: "open" as const };
    const run = fakeRunView({ state: "in_review", stage: "shipped", ended_at: ended, can_cancel: false, pr, chat: fakeChatView() });
    expect(runRow(run, "shipped", { now: FAKE_NOW })).toMatchObject({
      density: "open",
      glyph: { kind: "mark", mark: "shipped", word: "Shipped" },
      state: { kind: "word", word: "Shipped · chat open" },
      links: ["chat"],
      actions: ["message", "close"],
    });
    // No changes, the worker mid-reply: under Working with no conveyor (the run is not working)
    const busy = { ...run, state: "done" as const, pr: null, chat: fakeChatView({ worker_busy: true }) };
    expect(runRow(busy, "working", { now: FAKE_NOW })).toMatchObject({
      glyph: { kind: "mark", mark: "working", word: "Worker replying" },
      state: { kind: "word", word: "No changes · chat open" },
      links: ["chat"],
    });
    expect(runRow({ ...busy, chat: fakeChatView() }, "working", { now: FAKE_NOW }).glyph).toEqual({ kind: "mark", mark: "queued", word: "No changes" });
    // Closed: today's shipped line, with its read-only transcript among its links
    expect(runRow({ ...run, chat: fakeChatView({ state: "closed" }) }, "shipped", { now: FAKE_NOW })).toMatchObject({ density: "line", links: ["output", "chat"], actions: [] });
    // A working run takes messages too
    expect(runRow(fakeRunView({ chat: fakeChatView({ state: "none" }) }), "working", { now: FAKE_NOW }).actions).toEqual(["message", "cancel"]);
  });

  it("a stopped run: one line, where it stopped in words, and Try again when it can", () => {
    const run = fakeRunView({ state: "failed", stage: "working", ended_at: ended, can_cancel: false, can_retry: true });
    expect(runRow(run, "stopped", { now: FAKE_NOW })).toMatchObject({
      density: "line",
      glyph: { kind: "mark", mark: "stopped" },
      state: { kind: "word", word: "Stopped at Working" },
      // Its evidence pack's verdict, when it built one
      links: ["verdict"],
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
