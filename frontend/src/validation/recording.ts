import type { ChecklistItem, Fact, ValidationView } from "../api/validations";
import { GROUP, mention } from "./questions";
import { UPLOADS } from "./uploads";
import { either, lengthInWords, megabytes, nameText, SOURCE } from "./words";

/**
 * What the demo should show (#449), as a plan to record by: a few parts, one short clip each, made
 * from the checklist's own words. The checklist says what counts; only the parts are named here.
 */
export interface Part {
  title: string;
  /** Must-haves first. */
  items: ChecklistItem[];
}

export interface RecordingPlan {
  /** What the recording as a whole is, in the checklist's words. */
  whole: string | null;
  parts: Part[];
  /** Only if the answer is yes, and nobody answered yet. */
  maybe: { question: string; items: ChecklistItem[] }[];
  /** What no video can show, by what proves it. */
  elsewhere: { how: string; titles: string[] }[];
  /** The one to name as the example of those. */
  example: { how: string; title: string } | null;
  /** Words of the description that put items on the list. */
  words: string[];
}

/** The parts, in the order to record them. The first that fits an item takes it. */
const PARTS: readonly { title: string; has: RegExp }[] = [
  { title: "Connect it to Databricks", has: /^connected\.(?:guided_setup|named_connector|oauth|telemetry)\b/ },
  { title: "Use it on data", has: /^connected\.(?:uc|lakebase|iceberg)\b/ },
  { title: "Do what your product is for", has: /^connected\.(?:bi|transform|reverse_etl|orchestrate|security|privacy)\b/ },
  { title: "Let a customer in", has: /^built_on\.(?:deployment|auth|tenant_isolation)\b/ },
  { title: "Show it running on Databricks", has: /^built_on\.(?:core_platform|unity_catalog|cost_tags)\b/ },
  { title: "Genie and agents", has: /^(?:connected|built_on)\.genie(?:_mcp)?\b/ },
  { title: "The guardrail at work", has: /^connected\.guardrail\b/ },
  { title: "Connect the server", has: /^mcpm\.(?:server_auth|connection)\b/ },
  { title: "Call its tools", has: /^mcpm\.(?:playground|hosted_model)\b/ },
  { title: "Set up the share", has: /^delta_sharing\.(?:privileges|test_share)\b/ },
  { title: "Give Databricks access", has: /^delta_sharing\.(?:recipient|grant)\b/ },
  { title: "Sharing inside your product", has: /^delta_sharing\.(?:guided_setup|patterns)\b/ },
];
/** For an item that a newer checklist brings. */
export const OTHER_PART = "Also show";

/** The recording itself, which is the whole and no part of it. */
const isWhole = (i: ChecklistItem) => /^[a-z_]+\.demo$/.test(i.item_id);
const settled = (i: ChecklistItem) => i.status === "verified" || i.status === "not_applicable" || i.status === "databricks";
const demoShows = (i: ChecklistItem) => !settled(i) && i.unmet.some((group) => group.includes("demo"));
/** Nothing else proves it: what is not recorded now needs a second recording. */
export const onlyRecorded = (i: ChecklistItem) => i.unmet.some((group) => group.every((s) => s === "demo"));
/** Must-haves first, and of those what only a recording can show. */
const rank = (i: ChecklistItem) => (i.must_pass ? 0 : 2) + (onlyRecorded(i) ? 0 : 1);
const mustFirst = (items: readonly ChecklistItem[]) => [...items].sort((a, b) => rank(a) - rank(b));

/** The questions that change the recording most, at most three. What the description says is not asked. */
export function recordingQuestions(view: ValidationView): Fact[] {
  const weight = (fact: Fact) =>
    view.items.filter((i) => demoShows(i) && i.applies_when.includes(fact.fact_id)).reduce((sum, i) => sum + (i.must_pass ? 3 : 1), 0);
  return view.facts
    .filter((f) => f.value === null && weight(f) > 0 && mention(f.fact_id, view) === null)
    .sort((a, b) => weight(b) - weight(a))
    .slice(0, GROUP);
}

export function recordingPlan(view: ValidationView): RecordingPlan {
  const said = new Map(view.facts.filter((f) => f.value === null).map((f) => [f.fact_id, mention(f.fact_id, view)]));
  const open = (i: ChecklistItem) => view.facts.find((f) => i.applies_when.includes(f.fact_id) && said.get(f.fact_id) === null);
  const plan: RecordingPlan = { whole: null, parts: [], maybe: [], elsewhere: [], example: null, words: [] };
  const parts = [...PARTS.map(({ title }) => ({ title, items: [] as ChecklistItem[] })), { title: OTHER_PART, items: [] as ChecklistItem[] }];
  const words = new Set<string>();
  for (const item of view.items) {
    if (settled(item)) continue;
    const question = open(item);
    if (!demoShows(item)) {
      const missing = [...new Set(item.unmet.flat())];
      if (missing.length === 0 || question) continue;
      const how = either(missing.map((s) => SOURCE[s]));
      const same = plan.elsewhere.find((e) => e.how === how);
      if (same) same.titles.push(item.title);
      else plan.elsewhere.push({ how, titles: [item.title] });
      if (!plan.example && item.must_pass && !missing.includes("diagram")) plan.example = { how, title: item.title };
    } else if (isWhole(item)) plan.whole = item.ask;
    else if (question) {
      const same = plan.maybe.find((m) => m.question === question.question);
      if (same) same.items.push(item);
      else plan.maybe.push({ question: question.question, items: [item] });
    } else {
      const at = PARTS.findIndex((p) => p.has.test(item.item_id));
      parts[at < 0 ? PARTS.length : at].items.push(item);
      for (const id of item.applies_when) {
        const word = said.get(id)?.word;
        if (word) words.add(word.toLowerCase());
      }
    }
  }
  plan.parts = parts.filter((p) => p.items.length > 0).map((p) => ({ ...p, items: mustFirst(p.items) }));
  plan.words = [...words];
  return plan;
}

/** How many clips, and a length at which all of them fit in what is left. */
export function clipsInWords(parts: number, left: number | null): string {
  if (parts === 1) return "One short clip is enough.";
  const each = left === null ? 0 : Math.min(3, Math.floor(left / 60 / parts));
  return `Record ${parts} short clips, one for each part.${each > 0 ? ` At ${each} ${each === 1 ? "minute" : "minutes"} each, all of them fit.` : ""}`;
}

/** The plan as plain text, for whoever makes the recording. */
export function planText(plan: RecordingPlan, view: ValidationView): string {
  const line = (i: ChecklistItem) => `- ${i.must_pass ? "" : `Good to have, ${i.title}: `}${i.ask}${onlyRecorded(i) ? " (Only a recording can show this.)" : ""}`;
  const section = (title: string, lines: string[]) => (lines.length ? [`${title}\n${lines.join("\n")}`] : []);
  const limit = `Each clip: ${UPLOADS.demo.types}, up to ${megabytes(UPLOADS.demo.max)}.${view.demo_limit_s === null ? "" : ` All clips together: up to ${lengthInWords(view.demo_limit_s)}.`}`;
  return [
    `What to record for ${nameText(view.product_name)}`,
    [plan.parts.length > 0 && clipsInWords(plan.parts.length, view.demo_left_s), limit].filter(Boolean).join("\n"),
    ...plan.parts.flatMap((p, n) => section(`${n + 1}. ${p.title}`, p.items.map(line))),
    ...section("Only if it fits your product", plan.maybe.flatMap((m) => [m.question, ...m.items.map((i) => `  ${line(i)}`)])),
    ...section("A video cannot show these", plan.elsewhere.map((e) => `- With ${e.how}: ${e.titles.join("; ")}`)),
  ].join("\n\n");
}
