import type { ChecklistItem, RecordingLine, RecordingPlan, RecordingScript } from "../validations";
import { LIST_WORDS } from "./interview.fake";
import type { FakeValidation } from "./validations.fake";

/**
 * The demo script on the fake backend (#568): the shape of what `recording_plan.py` and `stored_plan.py` make. A few sentences
 * are the server's own. The rest has the item's title in it, which the server never does.
 */
export interface FakePlan {
  number: number;
  /** The answers of the plan before, when an answer changed. */
  before: FakeValidation["facts"] | null;
  /** Another partner type than before. */
  type: boolean;
  tip?: string;
}

const TYPES = { connected_isv: "a product that connects to Databricks", built_on: "a product built on Databricks", delta_sharing: "data sharing", mcpm: "an MCP server" } as const;
const PARTS: readonly [string, RegExp][] = [
  ["Connect it to Databricks", /^connected\.(guided_setup|oauth|named_connector)/],
  ["Use it on data", /^connected\.(uc|lakebase|iceberg)/],
  ["Do what your product is for", /^connected\.(bi|transform|reverse_etl|orchestrate|security|privacy)|^other\./],
  ["Genie and agents", /^connected\.genie/],
  ["The guardrail at work", /^connected\.guardrail/],
];
const FILM: Readonly<Record<string, string>> = {
  "connected.guided_setup": "Show the whole setup, from the first screen to a working connection.",
  "connected.oauth.u2m": "Show a person signing in to Databricks with OAuth from the product.",
  "connected.oauth.token_care": "Show a customer disconnecting the product.",
  "connected.uc.namespace": "Show the product using catalog.schema.table names, and a user without access being refused.",
  "connected.uc.least_privilege": "Show the product working for a user who is not an admin.",
  "connected.uc.metadata": "Show what the product reads from Unity Catalog, and what it writes back, such as tags or lineage.",
  "connected.uc.managed_tables": "Show a table the product creates, and in Databricks that it is a managed table.",
  "connected.lakebase.access": "Show the product connecting to Lakebase with OAuth, and no manual step.",
  "connected.genie.attribution": "Show a Genie answer in your product with its Explore in Genie link, or with “Powered by Genie” and a link to the source.",
  "connected.genie.links": "Show a Genie answer that contains a link, and open the link.",
};
const WHEN: Readonly<Record<string, string>> = {
  has_users: "If people sign in to Databricks through it", touches_data: "If it reads, writes or manages data in Databricks",
  uses_lakebase: "If it uses Lakebase", uses_genie: "If it shows answers from Genie", is_guardrail: "If it is a guardrail that Databricks calls",
};
const WHOLE = /^(connected|other)\.demo$/;

type Facts = FakeValidation["facts"];
function build(v: FakeValidation, items: readonly ChecklistItem[], facts: Facts): Omit<RecordingScript, "number" | "made_on" | "tip"> {
  const line = (i: ChecklistItem, proof: RecordingLine["proof"] = []): RecordingLine => ({ item_id: i.item_id, text: FILM[i.item_id] ?? (WHOLE.test(i.item_id) ? "Show the product being connected to Databricks, then used." : `Show this: ${i.title}.`), page: i.source_url, must: i.must_pass, proof });
  // `unmet` is less than what the item asks for once something is shown, and the script does not look at what is shown
  const sources = (i: ChecklistItem) => [...new Set([...i.unmet.flat(), ...i.evidence.filter((e) => e.answer === "supports").map((e) => e.source)])].filter((s) => s !== "partner");
  const said = items.filter((i) => i.who !== "databricks" && i.applies_when.every((f) => facts[f]?.value !== false));
  const openIn = (i: ChecklistItem) => i.applies_when.find((f) => !(f in facts));
  const demo = said.filter((i) => sources(i).includes("demo"));
  const parts = PARTS.flatMap(([title, of]) => {
    const lines = demo.filter((i) => of.test(i.item_id) && !WHOLE.test(i.item_id) && !openIn(i)).sort((a, b) => Number(b.item_id.endsWith("guided_setup")) - Number(a.item_id.endsWith("guided_setup"))).map((i) => line(i));
    return lines.length ? [{ title, seconds: 30 * lines.length, lines }] : [];
  });
  const questions = [...new Set(demo.flatMap((i) => openIn(i) ?? []))].map((f) => ({ fact_id: f, when: WHEN[f] ?? `If it does this: ${LIST_WORDS[f].toLowerCase()}`, lines: demo.filter((i) => openIn(i) === f).map((i) => line(i)) }));
  questions.sort((a, b) => b.lines.length - a.lines.length);
  const whole = demo.find((i) => WHOLE.test(i.item_id));
  return {
    seconds: parts.reduce((sum, p) => sum + p.seconds, 0), whole: whole ? line(whole) : null, parts,
    elsewhere: said.filter((i) => !openIn(i) && sources(i).length > 0 && !sources(i).includes("demo") && !i.item_id.endsWith(".diagram")).map((i) => ({ ...line(i, sources(i)), text: i.title })),
    not_clear: questions.slice(0, 3), more_open: Math.max(0, questions.length - 3), more_must: questions.slice(3).flatMap((q) => q.lines).filter((l) => l.must).length,
  };
}

/** `what_changed`, for one answer or two. */
function whatChanged(v: FakeValidation, items: readonly ChecklistItem[]): string | null {
  const plan = v.plan;
  if (plan?.type) return `New plan: you changed the partner type to ${TYPES[v.track!]}.`;
  if (!plan?.before) return null;
  const other = Object.keys(LIST_WORDS).filter((f) => plan.before![f]?.value !== v.facts[f]?.value);
  const words = (f: string) => LIST_WORDS[f][0].toLowerCase() + LIST_WORDS[f].slice(1);
  const say = (f: string) => (v.facts[f] ? `you said that it does ${v.facts[f].value ? "" : "not "}${words(f)}` : `you are not sure any more whether it does ${words(f)}`);
  const [was, now] = [plan.before, v.facts].map((facts) => build(v, items, facts).parts.map((p) => p.title));
  const fresh = now.flatMap((title, n) => (was.includes(title) ? [] : [n + 1]));
  const gone = was.filter((title) => !now.includes(title));
  const parts = [fresh.length && `part ${fresh.join(" and ")} is new`, gone.length && `“${gone.join("” and “")}” is not needed any more`].filter(Boolean).join(", ") || "what to film stays the same";
  return `New plan: ${other.map(say).join(", and ")}. ${parts[0].toUpperCase()}${parts.slice(1)}.`;
}

export function planView(v: FakeValidation, items: readonly ChecklistItem[]): RecordingPlan {
  if (!v.track) return { plan: null, full_checklist: false, changed: null };
  if (v.planFault) return { plan: null, full_checklist: true, changed: null };
  return { plan: { ...build(v, items, v.facts), number: v.plan?.number ?? null, made_on: "2026-12-29", tip: v.plan?.tip ?? null }, full_checklist: false, changed: whatChanged(v, items) };
}

/** `plan_number.py`: a new number for each press that changed an answer or the type. */
export function numbered<T>(v: FakeValidation, write: () => T): T {
  const [facts, track] = [{ ...v.facts }, v.track];
  const answer = write();
  const other = Object.keys(LIST_WORDS).some((f) => facts[f]?.value !== v.facts[f]?.value);
  if (v.track === track && !other) return answer;
  v.plan = { ...v.plan, number: (v.plan?.number ?? 0) + 1, before: track !== null && v.track === track ? facts : null, type: track !== null && v.track !== track };
  return answer;
}
