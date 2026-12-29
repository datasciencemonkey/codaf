// @vitest-environment node
import { describe, expect, it } from "vitest";
import agentState from "../../../backend/codaf/validation/agent_state.py?raw";
import builtOn from "../../../backend/codaf/validation/checklists/built_on.v1.json";
import connected from "../../../backend/codaf/validation/checklists/connected_isv.v1.json";
import sharing from "../../../backend/codaf/validation/checklists/delta_sharing.v1.json";
import mcp from "../../../backend/codaf/validation/checklists/mcpm.v2.json";
import type { PartnerType, ValidationView } from "../api/validations";
import { FRAMEWORK_PAGE, reviewedAgainst, REVIEWS_PAGE } from "./framework";
import { clipsInWords, ONLY_IF, OTHER_PART, planText, recordingPlan, recordingQuestions } from "./recording";

// What to record, before the first upload (#449), from the checklists the server really has. In node,
// because only there may a test read a file outside frontend/.

const LISTS = { connected_isv: connected, built_on: builtOn, delta_sharing: sharing, mcpm: mcp } as const;
const TYPES = Object.keys(LISTS) as PartnerType[];

function viewOf(track: PartnerType, { answers = {}, says = "" }: { answers?: Record<string, boolean>; says?: string } = {}): ValidationView {
  const { items, facts } = LISTS[track];
  return {
    product_name: "Sync", track, expectations: says, points: [], demo_limit_s: 900, demo_left_s: 900,
    facts: facts.map((f) => ({ fact_id: f.id, question: f.question, value: answers[f.id] ?? null, reason: null, answered_at: null })),
    items: items.map((i) => ({
      item_id: i.id, title: i.title, ask: i.ask, must_pass: i.must_pass, applies_when: i.applies_when ?? [], unmet: i.proof, evidence: [],
      status: i.who === "databricks" ? "databricks" : (i.applies_when ?? []).some((f: string) => answers[f] === false) ? "not_applicable" : "open",
    })),
  } as unknown as ValidationView;
}
const all = (track: PartnerType) => Object.fromEntries(LISTS[track].facts.map((f) => [f.id, true]));
const shotsOf = (view: ValidationView) => recordingPlan(view).parts.flatMap((p) => p.shots);
const ids = (view: ValidationView) => shotsOf(view).map((s) => s.item.item_id);
const asked = (view: ValidationView) => recordingQuestions(view).map((f) => f.fact_id);

describe("the plan", () => {
  it.each(TYPES)("shows every %s item that a demo can show, with words for the camera, answered or not", (track) => {
    const byDemo = LISTS[track].items.filter((i) => i.proof.some((g: string[]) => g.includes("demo"))).map((i) => i.id).filter((id) => !/^\w+\.demo$/.test(id));
    for (const answers of [{}, all(track)]) {
      const view = viewOf(track, { answers });
      const plan = recordingPlan(view);
      expect(ids(view).sort()).toEqual([...byDemo].sort());
      expect(plan.parts.map((p) => p.title)).not.toContain(OTHER_PART); // a new item needs a line in recording.ts
      // Something one can film, and nothing that only a text or code can say
      for (const film of [plan.whole!, ...shotsOf(view).map((s) => s.film)]) {
        expect(film).toMatch(/^Show /);
        expect(film).not.toMatch(/\b(?:tell us|point us|share the list|say which|upload|the code)\b/i);
      }
      // Each part is a clip, and all of them fit
      expect(plan.parts.length).toBeLessThanOrEqual(5);
      const said = `${clipsInWords(plan.parts, 900)} ${planText(plan, view)}`;
      expect(said).toContain("At 3 minutes each, all of them stay inside the limit.");
      expect(said).not.toMatch(/enough/);
      for (const { shots } of plan.parts) expect(shots.map((s) => Number(s.when !== null))).toEqual(shots.map((s) => Number(s.when !== null)).sort());
    }
    const plan = recordingPlan(viewOf(track));
    expect(shotsOf(viewOf(track)).filter((s) => s.when).every((s) => /^If (?!yes to)/.test(s.when!))).toBe(true);
    expect(planText(plan, viewOf(track)).includes(ONLY_IF)).toBe(LISTS[track].facts.length > 0);
    // What no video shows is named with what proves it, but for the diagram: that one is needed, and these are not
    const others = LISTS[track].items.filter((i) => !i.id.endsWith(".diagram") && i.proof.length > 0 && !i.proof.some((g: string[]) => g.includes("demo"))).map((i) => i.title);
    expect(recordingPlan(viewOf(track, { answers: all(track) })).elsewhere.flatMap((e) => e.titles)).toEqual(expect.arrayContaining(others));
    expect(planText(recordingPlan(viewOf(track, { answers: all(track) })), viewOf(track))).not.toContain("An architecture diagram");
  });

  it("asks at most three questions that most products can answer, and a rare one only when it is named", () => {
    expect(asked(viewOf("connected_isv"))).toEqual(["has_users", "touches_data", "uses_genie"]);
    expect(asked(viewOf("connected_isv", { says: "A person signs in and it shows Genie answers." }))).toEqual(["touches_data", "runs_unattended", "writes_data"]);
    expect(asked(viewOf("connected_isv", { says: "It may use Lakebase later." }))).toEqual(["uses_lakebase", "has_users", "touches_data"]);
    expect(asked(viewOf("built_on"))).toEqual(["uses_genie", "is_agent"]);
    expect(asked(viewOf("delta_sharing"))).toEqual(["embeds_sharing"]);
    expect(asked(viewOf("mcpm"))).toEqual([]);
  });

  it("keeps sign-in in sight without an answer, takes away what a no rules out, and names the rest", () => {
    const open = viewOf("connected_isv", { says: "It runs SQL and shows Genie answers." });
    const plan = recordingPlan(open);
    expect(plan.parts[0].shots.map((s) => s.item.item_id)).toContain("connected.oauth.u2m");
    expect(planText(plan, open)).toContain("\nIf people sign in to Databricks through it:\n  - Show a person signing in");
    expect(plan.words).toEqual(["genie"]);
    expect(plan.elsewhere.find((e) => e.how === "your code or your logs")?.titles).toContain("SQL connections carry your User-Agent");
    expect(planText(plan, open)).toContain("\nA video cannot show these. You can share these later. You do not need to.\n- With ");
    // The half of an item that is no picture
    expect(plan.elsewhere.find((e) => e.how === "a document or your code" || e.how === "your code or a document")?.titles).toContain("How tokens are stored, refreshed, kept out of logs and revoked");
    expect(plan.elsewhereOpen).toBe(true);
    const answered = viewOf("connected_isv", { answers: { has_users: true, uses_genie: false } });
    expect(shotsOf(answered).find((s) => s.item.item_id === "connected.oauth.u2m")?.when).toBeNull();
    expect(ids(answered).some((id) => id.includes(".genie."))).toBe(false);
  });

  it("leaves out what is shown already, puts an unknown item last, and says less when time is short", () => {
    const view = viewOf("mcpm");
    view.items.find((i) => i.item_id === "mcpm.playground")!.status = "verified";
    view.items.unshift({ ...view.items.find((i) => i.item_id === "mcpm.hosted_model")!, item_id: "mcpm.brand_new", title: "New" });
    const { parts } = recordingPlan(view);
    expect(parts.at(-1)).toMatchObject({ title: OTHER_PART, shots: [{ item: { item_id: "mcpm.brand_new" } }] });
    expect(ids(view)).not.toContain("mcpm.playground");
    expect(clipsInWords(parts, 100)).toBe("Record one short clip for each part.");
  });
});

it("says what the review is based on in the agent's own words, for every type", () => {
  const server = agentState.replace(/"\s*\n\s*"/g, "");
  for (const type of [null, ...TYPES]) expect(server).toContain(`"${reviewedAgainst(type)}"`);
  for (const page of [FRAMEWORK_PAGE, REVIEWS_PAGE]) expect(server).toContain(`"${page}"`);
});
