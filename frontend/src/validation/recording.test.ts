// @vitest-environment node
import { describe, expect, it } from "vitest";
import agentState from "../../../backend/codaf/validation/agent_state.py?raw";
import builtOn from "../../../backend/codaf/validation/checklists/built_on.v1.json";
import connected from "../../../backend/codaf/validation/checklists/connected_isv.v1.json";
import sharing from "../../../backend/codaf/validation/checklists/delta_sharing.v1.json";
import mcp from "../../../backend/codaf/validation/checklists/mcpm.v2.json";
import type { ChecklistItem, PartnerType, ValidationView } from "../api/validations";
import { FRAMEWORK_PAGE, reviewedAgainst } from "./framework";
import { clipsInWords, OTHER_PART, planText, recordingPlan, recordingQuestions } from "./recording";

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
const ids = (items: readonly ChecklistItem[]) => items.map((i) => i.item_id);

describe("the plan", () => {
  it.each(TYPES)("has every %s item once, in at most five named parts that fit the limit", (track) => {
    const view = viewOf(track, { answers: all(track) });
    const plan = recordingPlan(view);
    const shown = ids(plan.parts.flatMap((p) => p.items));
    const byDemo = LISTS[track].items.filter((i) => i.proof.some((g: string[]) => g.includes("demo"))).map((i) => i.id);
    expect([...shown, `${track === "connected_isv" ? "connected" : track}.demo`].sort()).toEqual([...byDemo].sort());
    expect(plan.parts.map((p) => p.title)).not.toContain(OTHER_PART); // a new item needs a part in recording.ts
    expect(plan.parts.length).toBeLessThanOrEqual(5);
    expect(clipsInWords(plan.parts.length, 900)).toContain("At 3 minutes each, all of them fit.");
    for (const { items } of plan.parts) {
      expect(items.map((i) => i.must_pass)).toEqual(items.map((i) => i.must_pass).sort((a, b) => Number(b) - Number(a)));
    }
    // What it cannot show is named with what proves it, and nothing is on both lists
    const others = plan.elsewhere.flatMap((e) => e.titles);
    expect(others.length + byDemo.length).toBe(LISTS[track].items.filter((i) => i.proof.length > 0).length);
    expect(planText(plan, view)).toContain(plan.parts[0].items[0].ask);
  });

  it("asks the three questions that change it most, and leaves the unanswered ones apart", () => {
    const view = viewOf("connected_isv", { says: "It runs SQL and shows Genie answers." });
    expect(recordingQuestions(view).map((f) => f.fact_id)).toEqual(["touches_data", "uses_lakebase", "is_guardrail"]);
    expect(recordingQuestions(viewOf("mcpm"))).toEqual([]);
    const plan = recordingPlan(view);
    expect(plan.parts.map((p) => p.title)).toEqual(["Connect it to Databricks", "Genie and agents"]);
    expect(plan.words).toEqual(["genie"]);
    expect(plan.maybe.find((m) => m.question.startsWith("Does the product read, write, stage"))?.items.length).toBe(3);
    // Its own words say "the code that sets it", so its title goes with them
    expect(planText(plan, view)).toContain("- Good to have, The product sets the User-Agent, not the customer: Point us at the code");
    expect(plan.example).toEqual({ title: "SQL connections carry your User-Agent", how: "your code or your logs" });
    // A no takes them away; a yes puts them in the plan
    const answered = recordingPlan(viewOf("connected_isv", { answers: { touches_data: true, uses_genie: false } }));
    expect(answered.parts.map((p) => p.title)).toEqual(["Connect it to Databricks", "Use it on data"]);
    expect(answered.maybe.some((m) => /Genie\?$/.test(m.question))).toBe(false);
  });

  it("leaves out what is shown already, puts an unknown item last, and says less when time is short", () => {
    const view = viewOf("mcpm");
    view.items.find((i) => i.item_id === "mcpm.playground")!.status = "verified";
    view.items.unshift({ ...view.items.find((i) => i.item_id === "mcpm.hosted_model")!, item_id: "mcpm.brand_new", title: "New" });
    const plan = recordingPlan(view);
    expect(plan.parts.at(-1)).toMatchObject({ title: OTHER_PART, items: [{ item_id: "mcpm.brand_new" }] });
    expect(ids(plan.parts.flatMap((p) => p.items))).not.toContain("mcpm.playground");
    expect(clipsInWords(3, 100)).toBe("Record 3 short clips, one for each part.");
    expect(clipsInWords(1, 900)).toBe("One short clip is enough.");
  });
});

it("says what the review is based on in the agent's own words, for every type", () => {
  const server = agentState.replace(/"\s*\n\s*"/g, "");
  for (const type of [null, ...TYPES]) expect(server).toContain(`"${reviewedAgainst(type)}"`);
  expect(server).toContain(`"${FRAMEWORK_PAGE}"`);
});
