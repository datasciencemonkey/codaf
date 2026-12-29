import type { ChecklistItem, Fact, ValidationView } from "../api/validations";
import { clock } from "./words";

/**
 * Which yes/no questions to ask (#379). A connected product has 26, and an unanswered one keeps
 * its items on the list, so a question is only worth asking while a "no" would take something
 * off. What the partner already told or showed us is not asked: it is taken as a yes, with the
 * word that says so, and can be corrected.
 */
export interface Mentioned {
  fact: Fact;
  /** The word itself, as the partner's text or demo has it. */
  word: string;
  /** Where the demo shows it; null when it is in the description. */
  at: number | null;
}

export interface Questions {
  /** Worth asking, most items first. */
  ask: Fact[];
  /** Taken as yes from the description or the demo. */
  mentioned: Mentioned[];
  answered: Fact[];
}

/** How many are asked at a time. */
export const GROUP = 3;

/**
 * Not a bare word that other things have too (#532): "User-Agent" is no agent, a page "loads", and nearly every product
 * shows lineage or a dashboard somewhere. A word that says too little only means that the question is asked.
 */
const WORDS: Readonly<Record<string, RegExp>> = {
  uses_sql: /\b(?:sql(?! server)|serverless warehouse|(?:runs?|sends?|executes?) (?:[\w-]+ ){0,2}quer(?:y|ies))\b/i,
  uses_api: /\b(?:apis?(?![ -](?:keys?|tokens?)\b)|sdk|cli)\b/i,
  uses_jdbc: /\bjdbc\b/i,
  uses_lakebase: /\blakebase\b/i,
  uses_iceberg: /\biceberg\b/i,
  is_embedded: /\b(?:embed(?:s|ded)? (?:[\w-]+ ){0,2}(?:in|into|inside|within) (?:another|other|a partner)|embeds (?:another|other|a partner))\b/i,
  has_users: /\b(?:signs? in|signed in|log(?:s|ged)? in|single sign-on)\b/i,
  runs_unattended: /\b(?:service principal|unattended|on a schedule|scheduled|overnight)\b/i,
  touches_data: /\b(?:tables?|catalogs?|schemas?)\b/i,
  writes_data: /\b(?:(?:writes?|loads?|ingests?|saves?) (?:[\w-]+ ){0,5}(?:to|into|in) (?:[\w-]+ ){0,3}(?:databricks|unity catalog|delta|lakehouse|(?:managed )?tables?|volumes?)|copy into)\b/i,
  stages_files: /\b(?:stag(?:es?|ing) (?:[\w-]+ ){0,2}files?|staged files?|staging (?:volume|location|area))\b/i,
  has_connector_list: /\b(?:connector (?:list|gallery|page)|list of (?:connectors|data sources)|(?:chooses?|picks?|selects?) an? (?:connector|data source))\b/i,
  uses_genie: /\bgenie\b/i,
  uses_genie_one: /\bgenie one\b/i,
  is_agent: /\b(?:(?:ai|autonomous|conversational) (?:agents?|assistants?)|chatbots?)\b/i,
  is_guardrail: /\b(?:ai guardrails?|guardrail (?:product|service)|is an? (?:[\w-]+ )?guardrail)\b/i,
  is_bi: /\b(?:bi (?:tool|product|platform)|business intelligence|(?:builds?|creates?|draws?|publish(?:es)?) (?:[\w-]+ ){0,2}(?:dashboards?|charts?|visuali[sz]ations?))\b/i,
  runs_python: /\b(?:(?:runs?|executes?|submits?) (?:[\w-]+ ){0,3}python(?! sdk)|python (?:notebooks?|udfs?))\b/i,
  uses_metric_views: /\bmetric views?\b/i,
  is_transform: /\b(?:transforms?|transformations?|cleans?(?! up))\b/i,
  is_reverse_etl: /\breverse etl\b/i,
  is_orchestrator: /\b(?:orchestrat\w+|starts? jobs?|runs? jobs?)\b/i,
  is_catalog: /\b(?:(?:data catalog|metadata|lineage) (?:tool|product|platform)|(?:is|as) an? (?:[\w-]+ )?data catalog)\b/i,
  is_observability: /\b(?:(?:observability|data quality) (?:tool|product|platform)|cost monitoring|monitors? (?:[\w-]+ ){0,3}(?:data quality|costs?|jobs?))\b/i,
  is_data_security: /\b(?:row-level security|column masks?|(?:manages?|sets?|creates?|applies) (?:[\w-]+ ){0,3}(?:row filters?|access polic(?:y|ies)))\b/i,
  is_data_privacy: /\b(?:(?:encrypts?|tokeni[sz]es?) (?:[\w-]+ ){0,3}(?:columns?|fields?|values?)|(?:column|field|data) (?:encryption|tokeni[sz]ation))\b/i,
  embeds_sharing: /\b(?:opensharing|delta sharing)\b/i,
};

/** The questions with no answer that decide whether this item applies at all (#455). */
export const openQuestions = (item: Pick<ChecklistItem, "applies_when" | "status">, facts: readonly Fact[]): Fact[] =>
  item.status === "not_applicable" ? [] : facts.filter((f) => f.value === null && item.applies_when.includes(f.fact_id));

/** Something speaks against it, and nobody said whether it applies: the answer comes before anything else. */
export const answerFirst = (item: Pick<ChecklistItem, "applies_when" | "status">, facts: readonly Fact[]): boolean =>
  (item.status === "failed" || item.status === "conflict") && openQuestions(item, facts).length > 0;

/** The items a "no" to this question would take off the list. */
export function itemsBehind(factId: string, items: readonly ChecklistItem[]): ChecklistItem[] {
  return items.filter((i) => i.applies_when.includes(factId) && i.status !== "not_applicable" && i.status !== "verified");
}

/**
 * A sentence that says no, or only maybe. Nothing is assumed from one: a wrong yes would keep items
 * on the list, and the partner would never be asked.
 */
const UNSURE = /\b(?:no|not|never|none|neither|nor|cannot|without|except|avoids?|instead|rather|unlike|unsupported|dropped|removed|stopped|deprecated|discontinued|planned|plans?|future|soon|later|roadmap|may|might|could|if|unless|optional(?:ly)?)\b|n['’]t\b/i;

/** Not after an abbreviation: a sentence cut in two there could lose its "no". */
const SENTENCE_END = /(?<!\b(?:e\.g|i\.e|etc|vs|incl))[.!?;]\s|\n/i;

/** The word, when every sentence that has it says yes; "" when one does not; null when none has it. */
function said(word: RegExp, texts: readonly (string | null)[]): string | null {
  let found: string | null = null;
  for (const sentence of texts.flatMap((t) => (t ?? "").split(SENTENCE_END))) {
    const hit = word.exec(sentence);
    if (!hit) continue;
    if (UNSURE.test(sentence)) return "";
    found ??= hit[0];
  }
  return found;
}

/** Why a question was taken as a yes: the partner's own word, and where it is. */
export const becauseOf = ({ word, at }: Omit<Mentioned, "fact">) => `“${word}” ${at === null ? "is in your description" : `is at ${clock(at)} in your demo`}.`;

export function mention(factId: string, view: ValidationView): Omit<Mentioned, "fact"> | null {
  const word = Object.hasOwn(WORDS, factId) ? WORDS[factId] : null;
  if (!word) return null;
  const shown = view.points.filter((p) => p.state === "confirmed" && !p.clip_withdrawn).map((p) => ({ at: p.start_s, word: said(word, [p.title, p.detail, p.evidence_text]) }));
  const told = said(word, [view.expectations]);
  // One "no" anywhere is enough to ask
  if (told === "" || shown.some((s) => s.word === "")) return null;
  const inDemo = shown.find((s) => s.word !== null);
  if (inDemo) return { word: inDemo.word!, at: inDemo.at };
  return told ? { word: told, at: null } : null;
}

/** The description has the word for this, whatever it says about it. */
export const namedIn = (factId: string, view: Pick<ValidationView, "expectations">) => Object.hasOwn(WORDS, factId) && WORDS[factId].test(view.expectations ?? "");

export function questionsFor(view: ValidationView): Questions {
  const out: Questions = { ask: [], mentioned: [], answered: [] };
  for (const fact of view.facts) {
    if (fact.value !== null) out.answered.push(fact);
    else {
      const said = mention(fact.fact_id, view);
      if (said) out.mentioned.push({ fact, ...said });
      else if (itemsBehind(fact.fact_id, view.items).length > 0) out.ask.push(fact);
    }
  }
  const weight = new Map(out.ask.map((f) => [f.fact_id, itemsBehind(f.fact_id, view.items).length]));
  out.ask.sort((a, b) => weight.get(b.fact_id)! - weight.get(a.fact_id)!);
  return out;
}

export const itemsLeft = (view: ValidationView) => view.items.filter((i) => i.status !== "not_applicable" && i.status !== "databricks").length;
