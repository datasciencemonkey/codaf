import type { Fact, InterviewCard, InterviewChoice, InterviewLine, PartnerType } from "../validations";
import { CONNECTED_FACTS } from "./checklist.fake";
import type { FakeValidation } from "./validations.fake";

/**
 * The card of the interview on the fake backend (#568): what `interview_store.py`, `interview.py` and `interview_words.py` do for
 * a page without a talk. The card is worked out on each read, from what the partner saved on it and from what is stored.
 */

/** What the partner saved on the card and did not accept yet, or accepted. */
export interface FakeCard {
  fields: Partial<Record<Field, string>>;
  answers: Record<string, InterviewChoice>;
  state: InterviewCard["state"];
  /** What was stored when it was saved last: a stored value that is another one now is newer, and wins. */
  base: Record<string, unknown>;
  confirmedAt: string | null;
  confirmedDigest: string | null;
}
type Field = "partner_name" | "product_name" | "description" | "track" | "user_agent";
const AT = "2026-12-29T10:00:00Z";

/** `LIST_WORDS` and `LIST_GROUPS`, in the server's own words. */
const LINES: Readonly<Record<string, Readonly<Record<string, string>>>> = {
  "People and AI": {
    has_users: "Let people sign in to Databricks",
    uses_genie: "Show answers from Genie",
    uses_genie_one: "Use Genie One",
    is_agent: "Act as an AI agent, or chat for its users",
    is_guardrail: "Act as a guardrail that Databricks calls to allow or deny a request",
    is_bi: "Show dashboards or reports (BI)",
  },
  Data: {
    touches_data: "Read, write or manage data in Databricks",
    writes_data: "Load data into Databricks",
    stages_files: "Put files in a staging area",
    is_transform: "Transform data in Databricks",
    is_reverse_etl: "Move data from Databricks to other systems",
    uses_metric_views: "Read Unity Catalog metric views",
    is_catalog: "Offer a data catalog or data lineage",
    embeds_sharing: "Let its customers share data with OpenSharing",
  },
  "How it connects": {
    uses_sql: "Run SQL on Databricks",
    uses_api: "Call Databricks APIs, SDKs or the CLI",
    uses_jdbc: "Connect with JDBC",
    uses_lakebase: "Use Lakebase",
    uses_iceberg: "Read or write tables through the Iceberg REST Catalog",
    runs_unattended: "Connect on its own, with no person signed in",
    is_embedded: "Run inside another partner's platform, or host another partner's product",
    has_connector_list: "Let people pick a connector or data source from a list",
  },
  "Running and protecting": {
    runs_python: "Run its users' Python on Databricks",
    is_orchestrator: "Start or schedule Databricks jobs",
    is_observability: "Monitor costs, jobs or data quality",
    is_data_security: "Manage who may see which data",
    is_data_privacy: "Encrypt or tokenize data",
  },
};
export const LIST_WORDS: Readonly<Record<string, string>> = Object.assign({}, ...Object.values(LINES));
const groupOf = (fact: string) => Object.keys(LINES).find((group) => fact in LINES[group])!;

const FOLLOWS_YES: Readonly<Record<string, string>> = {
  writes_data: "touches_data", stages_files: "touches_data", is_transform: "touches_data", is_reverse_etl: "touches_data",
  uses_iceberg: "touches_data", uses_metric_views: "touches_data", uses_jdbc: "uses_sql", uses_genie_one: "uses_genie",
};
const ONE_OF = [["uses_sql", "uses_api", "uses_jdbc", "uses_lakebase", "uses_iceberg"], ["has_users", "runs_unattended"], ["touches_data"]];
/** A few of `_HINTS` and `NAMES`: a word in the description keeps a line open, and one in a moment of the demo is shown beside a no. */
const NAMED: Readonly<Record<string, RegExp>> = {
  uses_genie: /\bgenie\b/i, uses_lakebase: /\blakebase\b/i, is_bi: /\b(?:dashboards?|reports?)\b/i, uses_sql: /\bsql\b/i,
  is_orchestrator: /\bjobs?\b/i, writes_data: /\b(?:loads?|writes?)\b/i, is_transform: /\b(?:transforms?|cleans?)\b/i,
};

/** The questions of a partner type, as the checklists have them. */
export const factsOf = (track: PartnerType | null): readonly { id: string; question: string }[] =>
  track === "connected_isv" ? CONNECTED_FACTS
  : track === "built_on" ? CONNECTED_FACTS.filter((f) => f.id === "uses_genie" || f.id === "is_agent")
  : track === "delta_sharing" ? [{ id: "embeds_sharing", question: "Is OpenSharing built into your product, so that your customers share data from it?" }]
  : [];
export const factViews = (v: FakeValidation): Fact[] => factsOf(v.track).map((f) => {
  const said = v.facts[f.id];
  return { fact_id: f.id, question: f.question, value: said?.value ?? null, reason: said?.reason ?? null, answered_at: said?.at ?? null };
});

const storedOf = (v: FakeValidation): Record<Field, string | null> =>
  ({ partner_name: v.partner, product_name: v.product, description: v.expectations, track: v.track, user_agent: v.userAgent });
const baseOf = (v: FakeValidation) => ({ ...storedOf(v), ...Object.fromEntries(Object.entries(v.facts).map(([f, a]) => [`fact:${f}`, a.value])) });

const IN_THE_LIST = "Confirmed in the list before the demo script, 2026-12-29.";

export function interviewView(v: FakeValidation, hash: (text: string) => string): InterviewCard {
  const [card, stored] = [v.card, storedOf(v)];
  const field = (name: Field) => (stored[name] !== null && stored[name] !== (card?.base[name] ?? null) ? stored[name] : (card?.fields[name] ?? stored[name]));
  const track = field("track") as PartnerType | null;
  const description = field("description");
  const facts = factsOf(track).map((f) => f.id);
  type Answer = Pick<InterviewLine, "source" | "quote"> & { value: InterviewChoice };
  const answers: Record<string, Answer> = {};
  for (const f of facts) {
    const [own, said] = [card?.answers[f], v.facts[f]];
    if (said && (own === undefined || ((own === "yes") !== said.value && card!.base[`fact:${f}`] !== said.value) || own === (said.value ? "yes" : "no")))
      answers[f] = { value: said.value ? "yes" : "no", source: own === undefined ? "stored" : "card", quote: own === undefined && said.reason !== IN_THE_LIST ? said.reason : null };
    else if (own) answers[f] = { value: own, source: "card", quote: null };
  }
  for (const [f, other] of Object.entries(FOLLOWS_YES)) if (facts.includes(other) && answers[f]?.value === "yes") answers[other] ??= answers[f];
  const undecided = ONE_OF.filter((group) => group.some((f) => facts.includes(f)) && !group.some((f) => answers[f]?.value === "yes")).flat();
  const open = facts.filter((f) => !answers[f] && (undecided.includes(f) || NAMED[f]?.test(description ?? "")));
  for (const [f, other] of Object.entries(FOLLOWS_YES)) if (facts.includes(other) && !answers[other] && !open.includes(other) && (open.includes(f) || answers[f]?.value === "unclear")) open.push(other);
  const inOrder = Object.values(LINES).flatMap((lines) => facts.filter((f) => f in lines));
  const line = (ids: string[], source: "list" | null): InterviewLine => {
    const [first, ...more] = ids.map((f) => LIST_WORDS[f]);
    const answer = answers[ids[0]];
    return {
      fact_ids: ids, words: [first, ...more.map((w) => w[0].toLowerCase() + w.slice(1))].join(", or "), group: groupOf(ids[0]),
      source: answer ? answer.source : source, quote: answer?.quote ?? null, file_id: null, at_s: null,
    };
  };
  const no = inOrder.filter((f) => (answers[f] ? answers[f].value === "no" : !open.includes(f)));
  const both = no.includes("uses_genie") && no.includes("uses_genie_one");
  const does_not = no.filter((f) => !(both && f === "uses_genie_one")).map((f) => {
    const one = line(both && f === "uses_genie" ? ["uses_genie", "uses_genie_one"] : [f], "list");
    const seen = v.points.find((p) => p.state !== "dismissed" && p.start_s !== null && NAMED[f]?.test(p.title));
    return seen ? { ...one, file_id: seen.file_id, at_s: seen.start_s } : one;
  });
  const wanted = (f: string) => (no.includes(f) ? false : answers[f]?.value === "yes" ? true : null);
  const view: Omit<InterviewCard, "digest"> = {
    state: card?.state ?? "none", partner_name: field("partner_name")!, product_name: field("product_name")!, description, track, user_agent: field("user_agent"),
    does: inOrder.filter((f) => answers[f]?.value === "yes").map((f) => line([f], null)), does_not,
    not_clear: facts.filter((f) => !no.includes(f) && answers[f]?.value !== "yes").map((f) => line([f], null)),
    missing: [...(description ? [] : ["description" as const]), ...(track ? [] : ["track" as const])],
    changes: [
      ...(["partner_name", "product_name", "description", "track", "user_agent"] as const).filter((name) => field(name) !== stored[name]),
      ...facts.filter((f) => wanted(f) !== (v.facts[f]?.value ?? null)),
    ],
    confirmed_at: card?.confirmedAt ?? null,
  };
  const { state: _state, changes: _changes, confirmed_at: _at, ...onIt } = view;
  return { ...view, digest: hash(JSON.stringify(onIt)).slice(0, 16) };
}

type Refusal = [status: number, code: string, message: string];
const CHANGED: Refusal = [409, "card_changed", "This summary changed since you saw it, so nothing was saved. Look at it again."];

/** `without_secrets`, for one kind of token. */
const TOKEN = /\bdapi[0-9a-f]{32}\b/g;
const TAKEN_OUT = "[a password or token was removed]";

/** `PUT .../interview`. */
export function saveCard(v: FakeValidation, body: Record<string, unknown>, hash: (text: string) => string): Refusal | null {
  const now = interviewView(v, hash);
  for (const [name, what] of [["partner_name", "partner name"], ["product_name", "product name"], ["description", "description"]])
    if (typeof body[name] === "string" && !(body[name] as string).trim()) return [422, `${name === "description" ? "expectations" : name}_empty`, `The ${what} is empty. Fill it in and try again.`];
  const choices = (body.choices ?? {}) as Record<string, InterviewChoice>;
  if (Object.keys(choices).some((f) => !(f in LIST_WORDS))) return [404, "fact_not_found", "This question is not on the checklist any more. Reload the page."];
  const fields: FakeCard["fields"] = { partner_name: now.partner_name, product_name: now.product_name };
  for (const name of ["description", "track", "user_agent"] as const) if (now[name] !== null) fields[name] = now[name]!;
  for (const name of ["partner_name", "product_name", "description", "track"] as const) if (body[name]) fields[name] = String(body[name]).trim().replace(TOKEN, TAKEN_OUT);
  if (body.user_agent) {
    const product = /[\w.-]*_[\w.-]+/.exec(String(body.user_agent))?.[0];
    if (!product) return [422, "bad_user_agent", "Use up to 128 letters, digits, dots, dashes or underscores, without a version."];
    fields.user_agent = product;
  }
  // What the card said of each question before, also of those of another type
  const answers = { ...v.card?.answers };
  for (const [value, lines] of [["yes", now.does], ["no", now.does_not], ["unclear", now.not_clear]] as const)
    for (const l of lines) for (const f of l.fact_ids) if (l.source === "card") answers[f] = value;
  Object.assign(answers, choices);
  for (const [f, other] of Object.entries(FOLLOWS_YES)) if (answers[f] === "yes" && choices[other] === "no") answers[other] = "yes";
  if (body.digest !== now.digest) {
    // The same save again, as after a double click: the card has all of it
    const same = (a: object, b: object) => JSON.stringify(Object.entries(a).sort()) === JSON.stringify(Object.entries(b).sort());
    return v.card && same(fields, v.card.fields) && same(answers, v.card.answers) ? null : CHANGED;
  }
  v.card = { fields, answers, state: "ready", base: baseOf(v), confirmedAt: v.card?.confirmedAt ?? null, confirmedDigest: v.card?.confirmedDigest ?? null };
  return null;
}

/** `POST .../interview/confirm`, once a check is open. */
export function confirmCard(v: FakeValidation, digest: unknown, hash: (text: string) => string): Refusal | null {
  const now = interviewView(v, hash);
  if (v.card && digest === v.card.confirmedDigest && now.changes.length === 0) return null; // the same press again
  if (digest !== now.digest) return CHANGED;
  if (now.missing.length > 0) return [409, "draft_incomplete", "The description or the type of your product is missing. Fill it in and try again."];
  const named = [["partner", now.partner_name], ["product", now.product_name]].filter(([, name]) => name.includes(TAKEN_OUT)).map(([what]) => `the ${what} name`).join(" and ");
  if (named) return [409, "secret_found", `T${named.slice(1)} ${named.includes(" and ") ? "have" : "has"} what looks like a password or a token, so nothing was saved. Take it out, then accept again.`];
  Object.assign(v, { partner: now.partner_name, product: now.product_name, expectations: now.description, track: now.track, userAgent: now.user_agent });
  for (const l of now.does) for (const f of l.fact_ids) v.facts[f] = v.facts[f]?.value ? v.facts[f] : { value: true, reason: null, at: AT };
  for (const l of now.does_not) for (const f of l.fact_ids) v.facts[f] = v.facts[f]?.value === false ? v.facts[f] : { value: false, reason: l.quote ?? IN_THE_LIST, at: AT };
  for (const l of now.not_clear) for (const f of l.fact_ids) delete v.facts[f];
  v.card = {
    fields: {}, answers: v.card?.answers ?? {}, state: "confirmed", base: baseOf(v), confirmedAt: AT, confirmedDigest: now.digest,
  };
  return null;
}
