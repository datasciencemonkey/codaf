import { describe, expect, it } from "vitest";
import { createFakeApi, type FakeApi } from "../api/fake";
import { REUSED_BOX, STOPPED_BOX } from "../api/fake/scenarios.fake";
import type { SkillAdditionView } from "../api/views";
import { agentAct, ALREADY_FRESH, checkShownBundle, newConversation, NEW_CONVERSATION_SAID, STILL_REPLYING } from "./agentActions";

// Floorplan S5 (#223): every Agent sheet action is one write through the existing skills and
// preferences modules, and approving a skill is bound to the very bundle the sheet showed.

const NOW = Date.parse("2026-12-21T14:00:00Z");
const CSRF = "fake-csrf";

async function firstReview(api: FakeApi): Promise<SkillAdditionView> {
  const view = await api.views.getAgent();
  return view.pending_skills[0];
}

const additionOf = (api: FakeApi, id: string) => api.fake.world.agent.additions.find((a) => a.addition_id === id)!;

describe("agentAct", () => {
  it("approves a skill with the sha256 of the files shown, through the skills module", async () => {
    const api = createFakeApi("needsApproval", { now: NOW });
    const review = await firstReview(api);
    expect(await checkShownBundle(review)).toEqual({ kind: "verified" });

    const outcome = await agentAct(api, CSRF, { type: "approve_skill", addition: review });

    expect(outcome).toEqual({ ok: true, said: "Added pr-conventions. It applies from the next run." });
    expect(api.fake.requests).toContain(`POST /api/skills/additions/${review.addition_id}/approve`);
    expect(additionOf(api, review.addition_id).status).toBe("published");
  });

  it("sends nothing when what was shown is not the bundle the hash names", async () => {
    const api = createFakeApi("needsApproval", { now: NOW });
    const review = await firstReview(api);
    const tampered = [
      { ...review, skill_md: review.skill_md.replace("Squash merge", "Rebase") },
      { ...review, text_files: [] },
    ];
    for (const addition of tampered) {
      expect(await checkShownBundle(addition)).toEqual({ kind: "mismatch" });
      const outcome = await agentAct(api, CSRF, { type: "approve_skill", addition });
      expect(outcome.ok).toBe(false);
      expect(!outcome.ok && outcome.error).toBe("What's shown here isn't what you'd approve. Discard it and check the skill again.");
    }
    expect(api.fake.requests.some((r) => r.endsWith("/approve"))).toBe(false);
    expect(additionOf(api, review.addition_id).status).toBe("pending");
  });

  it("verifies a bundle with an image it cannot show through the image's sha256 in the view", async () => {
    const api = createFakeApi("errors", { now: NOW });
    const review = await firstReview(api);
    expect(await checkShownBundle(review)).toEqual({ kind: "verified" });
    const withImage = (sha256: string | null) => ({
      ...review,
      files: review.files.map((f) => (f.path === "assets/logo.png" ? { ...f, sha256 } : f)),
    });
    // Another image than the one the hash names; or a backend that sends no per-file hash (#233)
    expect(await checkShownBundle(withImage("0".repeat(64)))).toEqual({ kind: "mismatch" });
    expect(await checkShownBundle(withImage(null))).toEqual({ kind: "unshown", paths: ["assets/logo.png"] });
    // A malformed hash is a mismatch even beside an image that has none
    const odd = withImage(null);
    expect(await checkShownBundle({ ...odd, files: [...odd.files, { path: "assets/b.png", size: 3, sha256: "not-a-hash" }] })).toEqual({ kind: "mismatch" });

    expect((await agentAct(api, CSRF, { type: "approve_skill", addition: review })).ok).toBe(true);
    expect(additionOf(api, review.addition_id).status).toBe("published");
  });

  it("changes where runs go, and creates, stops and deletes reusable Sandboxes (#290)", async () => {
    const api = createFakeApi("reuseSandbox", { now: NOW });
    const world = api.fake.world;
    const busy = world.runs.find((r) => r.box === REUSED_BOX && r.state === "running")!.run_id;
    // A refusal comes back in the backend's own words
    expect(await agentAct(api, CSRF, { type: "stop_sandbox", name: REUSED_BOX })).toEqual({
      ok: false,
      error: `Run ${busy} is using it. Wait for the run to end, or cancel it`,
    });
    expect(await agentAct(api, CSRF, { type: "delete_sandbox", name: STOPPED_BOX })).toEqual({
      ok: true,
      said: `Deleted ${STOPPED_BOX} and its files.`,
    });
    expect(api.fake.requests).toContain(`DELETE /api/sandboxes/${STOPPED_BOX}`);
    expect(await agentAct(api, CSRF, { type: "delete_sandbox", name: "omni-box" })).toEqual({
      ok: false,
      error: "No reusable Sandbox of yours has that name",
    });
    expect(await agentAct(api, CSRF, { type: "set_sandbox_mode", mode: "new_each_run" })).toEqual({
      ok: true,
      said: "Each new run gets a new Sandbox.",
    });
    expect(world.sandboxes).toMatchObject({ mode: "new_each_run", selected: null });
    expect((await agentAct(api, CSRF, { type: "use_sandbox", name: REUSED_BOX })).ok).toBe(true);
    expect(world.sandboxes).toMatchObject({ mode: "reuse", selected: REUSED_BOX });
    expect(await agentAct(api, CSRF, { type: "create_sandbox" })).toEqual({
      ok: true,
      said: "Creating a reusable Sandbox. It takes about half a minute.",
    });
    expect(world.sandboxes?.boxes.filter((b) => b.status === "creating")).toHaveLength(1);
  });

  it("turns every other sheet action into one write on the existing modules", async () => {
    const api = createFakeApi("needsApproval", { now: NOW });
    const view = await api.views.getAgent();
    const added = view.skills.find((s) => s.source === "added" && s.can_remove)!;
    const suggested = view.preferences.find((p) => p.status === "suggested")!;
    const active = view.preferences.find((p) => p.status === "active")!;
    const review = view.pending_skills[0];

    const said = async (action: Parameters<typeof agentAct>[2]) => {
      const outcome = await agentAct(api, CSRF, action);
      expect(outcome.ok, action.type).toBe(true);
      return outcome.ok ? outcome.said : "";
    };
    expect(await said({ type: "set_builtin_skills", enabled: false })).toBe(
      "Built-in skills are off. New runs and the agent in chat won't use them."
    );
    expect(await said({ type: "set_builtin_skills", enabled: true })).toBe("Built-in skills are on. New runs and the agent in chat use them.");
    expect(await said({ type: "share_builtin" })).toBe("Sharing the built-in skills to Unity Catalog. It runs in the background.");
    expect(await said({ type: "save_location", catalog: " main " })).toBe("Saved.");
    expect(await said({ type: "check_skill", input: { source: "git", url: "https://github.com/acme/skills/tree/main/lint-rules" } })).toBe(
      "It passed the check. Review every file, then approve."
    );
    expect(await said({ type: "discard_skill", addition: review })).toBe("Discarded pr-conventions. Nothing was added.");
    expect(await said({ type: "remove_skill", skill: added })).toBe("Removed acme-style. Later runs won't have it.");
    expect(await said({ type: "use_preference", preference: suggested })).toBe("The agent uses this from now on.");
    expect(await said({ type: "remove_preference", preference: active })).toBe("Removed. The agent won't be told this again.");

    expect(api.fake.requests.filter((r) => !r.startsWith("GET"))).toEqual([
      "PUT /api/agent/builtin-skills",
      "PUT /api/agent/builtin-skills",
      "POST /api/skills/publish-vendored",
      "PUT /api/skills/settings",
      "POST /api/skills/additions",
      `POST /api/skills/additions/${review.addition_id}/reject`,
      `POST /api/skills/additions/${added.skill_id}/remove`,
      `POST /api/preferences/${suggested.preference_id}/activate`,
      `DELETE /api/preferences/${active.preference_id}`,
    ]);
  });

  it("never rejects: a refused write or a lost connection comes back in plain words", async () => {
    const api = createFakeApi("firstRun", { now: NOW });
    const refused = await agentAct(api, CSRF, { type: "check_skill", input: { source: "uc", name: "main.shared.lint" } });
    expect(refused).toEqual({ ok: false, error: "Sign in with secure code to add skills" });

    const offline: FakeApi = { ...api, skills: () => ({ get: () => Promise.reject(new TypeError("Failed to fetch")), send: () => Promise.reject(new TypeError("Failed to fetch")) }) };
    expect(await agentAct(offline, CSRF, { type: "set_builtin_skills", enabled: false })).toEqual({ ok: false, error: "Couldn't reach PartyFact. Try again." });

  });

  it("starts a new conversation, and says so in plain words while the agent is still replying (#303)", async () => {
    const api = createFakeApi("runsInFlight", { now: NOW });
    expect(await newConversation(api, CSRF)).toEqual({ ok: true, said: NEW_CONVERSATION_SAID });
    expect((await api.views.listEarlierConversations()).total).toBe(1);
    // Nothing said in the new one yet: nothing is sent, and it says so
    expect(await newConversation(api, CSRF)).toEqual({ ok: true, said: ALREADY_FRESH });
    expect(api.fake.requests.filter((r) => r === "POST /api/conversation/new")).toHaveLength(1);
    await api.conversation.sendOwnerTurn("hello", null, CSRF);
    expect(await newConversation(api, CSRF)).toEqual({ ok: false, error: STILL_REPLYING });
  });
});
