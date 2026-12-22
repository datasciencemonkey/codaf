import { describe, expect, it } from "vitest";
import { FAKE_NOW, fakeChatView, fakeRepoSummary, fakeRunView } from "../api/fake/runView.fake";
import type { RunView } from "../api/types";
import { announcement, earlierCaption, lanesOf, ordinal, repoChips, repoLabel, trackOf } from "./runsModel";

// Floorplan S1 (#209): the runs surface's pure model. Where a run is on its five stations and
// what that says in words; the repo chips and lanes (D1); what a live region announces.

const ago = (ms: number) => new Date(FAKE_NOW - ms).toISOString();
const counts = (over: Parameters<typeof fakeRepoSummary>[0]) => ({ ...fakeRepoSummary(over), unfinished: 0 });

describe("trackOf", () => {
  it("puts a run on the station it reached, drawn with its state's mark and said in words", () => {
    const cases: [Partial<RunView>, number, string, string][] = [
      [{ state: "queued", stage: "queued", queue_position: 1, event_count: 0 }, 0, "queued", "Queued · 1st in line"],
      [{ state: "dispatched", stage: "sandbox" }, 1, "starting", "Starting"],
      [{ state: "running", stage: "working", event_count: 12 }, 2, "working", "Working · 12 events"],
      [{ state: "awaiting_input", stage: "working", needs_you: { reason: "approval", approval_ids: ["command:1"] } }, 2, "waiting", "Waiting for you"],
      [{ state: "paused_auth", stage: "working", needs_you: { reason: "sign_in", approval_ids: [] } }, 2, "waiting", "Waiting for you · sign in"],
      [{ state: "publishing", stage: "publishing" }, 3, "publishing", "Publishing"],
      [{ state: "in_review", stage: "shipped" }, 4, "shipped", "Shipped"],
      [{ state: "failed", stage: "working" }, 2, "stopped", "Stopped at Working"],
      [{ state: "cancelled", stage: "sandbox" }, 1, "cancelled", "Cancelled"],
      [{ state: "closed_unmerged", stage: "publishing" }, 3, "cancelled", "Closed without merging"],
      [{ state: "running", stage: "working", event_count: 1, attempt: 2 }, 2, "working", "Working · 1 event · 2nd try"],
      // Still running in its Sandbox, but it cannot finish until the owner signs in again
      [{ state: "running", stage: "working", needs_you: { reason: "sign_in", approval_ids: [] } }, 2, "working", "Working · sign in to finish"],
      // "Waiting for you" only while the server says something waits (the Next line counts the
      // same): a run tried again stays needs_human with nothing asked of the owner (#260), and an
      // answered or fully decided pause resumes on the worker's next tick
      [{ state: "needs_human", stage: "working", needs_you: null }, 2, "stopped", "Stopped at Working"],
      [{ state: "awaiting_input", stage: "working", needs_you: null }, 2, "starting", "Resuming"],
      // An open chat (#316) that left no changes reads needs_human live: it is no stop
      [{ state: "needs_human", stage: "working", needs_you: { reason: "stopped", approval_ids: [] }, chat: fakeChatView() }, 2, "queued", "No changes · chat open"],
    ];
    for (const [over, reached, mark, caption] of cases) {
      const track = trackOf(fakeRunView(over), FAKE_NOW);
      expect([track.reached, track.mark, track.caption], over.state).toEqual([reached, mark, caption]);
    }
    expect(trackOf(fakeRunView({ state: "publishing", stage: "publishing" }), FAKE_NOW).label).toBe(
      "Station 4 of 5: Publishing"
    );
  });

  it("says why a queued run has not started in the backend's own words, keeping which try it is (#302)", () => {
    const held = (over: Parameters<typeof fakeRunView>[0] = {}) =>
      fakeRunView({
        state: "queued",
        stage: "queued",
        queue_position: 1,
        needs_you: { reason: "sign_in", approval_ids: [] },
        held_reason: { check: "auth_runway", caption: "Sign in to Databricks so this run can start." },
        ...over,
      });
    expect(trackOf(held(), FAKE_NOW)).toMatchObject({ mark: "queued", reached: 0, caption: "Sign in to Databricks so this run can start." });
    expect(trackOf(held({ attempt: 2 }), FAKE_NOW).caption).toBe("2nd try · Sign in to Databricks so this run can start.");
    // A busy reusable Sandbox (#290) is one more hold, in the same words: no caption of its own
    const box = { check: "reusable_sandbox" as const, caption: "Waiting for Sandbox pf-box-1a2b3c4d5e: another run is using it, or it is still being set up." };
    expect(trackOf(held({ needs_you: null, held_reason: box, waiting_for_sandbox: "pf-box-1a2b3c4d5e" }), FAKE_NOW).caption).toBe(box.caption);
    // No hold: it is simply next in line. A hold is a queued run's: any other state says its own
    expect(trackOf(held({ held_reason: null, needs_you: null }), FAKE_NOW).caption).toBe("Queued · 1st in line");
    expect(trackOf(held({ state: "running", stage: "working", needs_you: null }), FAKE_NOW).caption).toBe("Working · 3 events");
  });

  it("goes quiet after a minute with no event, only while working", () => {
    const quiet = trackOf(fakeRunView({ last_event_at: ago(150_000), event_count: 4 }), FAKE_NOW);
    expect([quiet.quiet, quiet.caption]).toEqual([true, "Working · quiet 2m"]);
    expect(trackOf(fakeRunView({ last_event_at: ago(59_000) }), FAKE_NOW).quiet).toBe(false);
    const publishing = fakeRunView({ state: "publishing", stage: "publishing", last_event_at: ago(600_000) });
    expect(trackOf(publishing, FAKE_NOW).quiet).toBe(false);
  });
});

describe("earlierCaption", () => {
  it("says what happened to an attempt a newer one carried on from, never Shipped or Cancelled (#293)", () => {
    const said = (over: Parameters<typeof fakeRunView>[0]) => earlierCaption(fakeRunView(over), FAKE_NOW);
    // Tried again after a stop: where it stopped
    expect(said({ state: "failed", stage: "working" })).toBe("Stopped at Working");
    expect(said({ state: "needs_human", stage: "sandbox", needs_you: null })).toBe("Stopped at Sandbox");
    // The worker ends an answered run as done, and one whose requests were decided as cancelled,
    // and continues both as the next attempt: neither shipped nor was cancelled by the owner
    expect(said({ state: "done", stage: "working" })).toBe("Resumed as the next try");
    expect(said({ state: "cancelled", stage: "working" })).toBe("Resumed as the next try");
    // A pull request closed without merging says so
    expect(said({ state: "closed_unmerged", stage: "shipped", pr: { url: "https://github.com/a/b/pull/1", number: 1, state: "closed" } })).toBe("Closed without merging");
  });
});

describe("ordinal", () => {
  it("says places and tries in plain English ordinals", () => {
    expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101, 112].map(ordinal)).toEqual([
      "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "101st", "112th",
    ]);
  });
});

describe("repoLabel", () => {
  it("names a repo owner/name, however the run was given it", () => {
    // Live, a run asked for by URL kept the URL as its repo
    expect(repoLabel("https://github.com/datasciencemonkey/partyfact-demo")).toBe("datasciencemonkey/partyfact-demo");
    expect(repoLabel("https://github.com/acme/connector.git/")).toBe("acme/connector");
    expect(repoLabel("git@github.com:acme/connector.git")).toBe("acme/connector");
    expect(repoLabel("acme/connector")).toBe("acme/connector");
    // Anything else is shown as it came
    expect(repoLabel("https://github.com/acme")).toBe("https://github.com/acme");
  });
});

describe("repoChips", () => {
  const repos = ["a/1", "a/2", "a/3", "a/4", "a/5", "a/6", "a/7"].map((repo) => counts({ repo }));

  it("shows five repos, folds the rest, and keeps the selected one in view", () => {
    const plain = repoChips(repos, null);
    expect(plain.visible.map((r) => r.repo)).toEqual(["a/1", "a/2", "a/3", "a/4", "a/5"]);
    expect(plain.overflow.map((r) => r.repo)).toEqual(["a/6", "a/7"]);

    const picked = repoChips(repos, "a/7");
    expect(picked.visible.map((r) => r.repo)).toEqual(["a/1", "a/2", "a/3", "a/4", "a/7"]);
    expect(picked.overflow.map((r) => r.repo)).toEqual(["a/5", "a/6"]);
  });
});

describe("lanesOf", () => {
  it("gives each repo a lane in chip order; a lane with nothing to do starts collapsed", () => {
    const repos = [
      counts({ repo: "acme/mcp", needs_you: 1, working: 0, shipped: 1 }),
      counts({ repo: "acme/connector", needs_you: 0, working: 1, shipped: 0 }),
      counts({ repo: "acme/share", needs_you: 0, working: 0, shipped: 1 }),
    ];
    const working = [fakeRunView({ run_id: "w", repo: "acme/connector" })];
    const shipped = [
      fakeRunView({ run_id: "s1", repo: "acme/share", state: "done", stage: "shipped" }),
      fakeRunView({ run_id: "s2", repo: "acme/mcp", state: "done", stage: "shipped" }),
    ];
    // A run whose repo has no summary still gets a lane rather than vanishing
    const stopped = [fakeRunView({ run_id: "x", repo: "acme/old", repo_url: null, state: "cancelled" })];

    const lanes = lanesOf(repos, { working, shipped, stopped });
    expect(lanes.map((l) => [l.repo.repo, l.working.length, l.shipped.length, l.stopped.length, l.startsCollapsed])).toEqual([
      ["acme/mcp", 0, 1, 0, false],
      ["acme/connector", 1, 0, 0, false],
      ["acme/share", 0, 1, 0, true],
      ["acme/old", 0, 0, 1, true],
    ]);
  });
});

describe("announcement", () => {
  it("says each change the Floor animates, once, in words (§4.2: every animation has its sentence)", () => {
    const before = fakeRunView({ state: "publishing", stage: "publishing" });
    const shipped = fakeRunView({ state: "in_review", stage: "shipped", pr: { url: "https://github.com/acme/connector/pull/42", number: 42, state: null } });
    const running = fakeRunView({ state: "running", sandbox: { name: "pf-run-08", state: "starting", url: null, deleted_at: null, reusable: false } });
    expect(announcement(before, shipped)).toBe("Run 08 shipped: pull request #42 opened for acme/connector.");
    expect(announcement(running, fakeRunView({ state: "failed" }))).toBe("Run 08 stopped.");
    expect(announcement(running, fakeRunView({ state: "cancelled" }))).toBe("Run 08 was cancelled.");
    // A run first seen after the first read, a turn to the owner, a link that became real
    expect(announcement(null, fakeRunView({ state: "queued" }))).toBe("Run 08 added for acme/connector.");
    expect(announcement(running, { ...running, state: "awaiting_input", needs_you: { reason: "approval", approval_ids: ["command:1"] } })).toBe(
      "Run 08 is waiting for you."
    );
    // A queued run held for GitHub (an app restart disconnects it, #258) is not the owner's turn
    const queued = fakeRunView({ state: "queued", stage: "queued" });
    expect(announcement(queued, { ...queued, needs_you: { reason: "connect_github", approval_ids: [] } })).toBe(
      "Run 08 is waiting for GitHub."
    );
    expect(announcement(running, { ...running, sandbox: { name: "pf-run-08", state: "running", url: "https://x.example/sb", deleted_at: null, reusable: false } })).toBe(
      "Run 08: its Sandbox is ready."
    );
    expect(announcement(before, before)).toBeNull();
  });
});
