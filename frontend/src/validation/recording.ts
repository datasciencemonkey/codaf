import type { ChecklistItem, Fact, ProofSource, ValidationView } from "../api/validations";
import { GROUP, mention, namedIn } from "./questions";
import { UPLOADS } from "./uploads";
import { either, lengthInWords, megabytes, nameText, SOURCE } from "./words";

/**
 * What the demo should show (#449), as a plan to record by: a few parts, one short clip each. The
 * checklist says what counts and how it is proven. Its own texts also ask for code and documents, so
 * the words for the camera are here, one sentence for each item that a demo can show.
 */
export interface Shot {
  item: ChecklistItem;
  film: string;
  /** "If it loads data": nobody said yet whether it does. Null when it applies. */
  when: string | null;
}

export interface Part {
  title: string;
  /** What applies comes first, and of that the must-haves. */
  shots: Shot[];
}

export interface RecordingPlan {
  /** What all clips together show. */
  whole: string | null;
  parts: Part[];
  /** What no video can show, by what proves it. */
  elsewhere: { how: string; titles: string[] }[];
  /** Some of those depend on a question that has no answer. */
  elsewhereOpen: boolean;
  /** Words of the description that put items on the list. */
  words: string[];
}

const SETUP = "Connect it to Databricks";
const DATA = "Use it on data";
const PURPOSE = "Do what your product is for";
const GENIE = "Genie and agents";
const GUARDRAIL = "The guardrail at work";
const ENTER = "Let a customer in";
const RUNS = "Show it running on Databricks";
const SERVER = "Connect the server";
const TOOLS = "Call its tools";
const SHARE = "Set up the share";
const ACCESS = "Give Databricks access";
const INSIDE = "Sharing inside your product";
/** For an item that a newer checklist brings. */
export const OTHER_PART = "Also show";
/** The order to record them in. */
const ORDER = [SETUP, DATA, PURPOSE, ENTER, RUNS, GENIE, GUARDRAIL, SERVER, TOOLS, SHARE, ACCESS, INSIDE, OTHER_PART];

/** The part, what to film, and what the item also asks for that no video shows. */
const FILM: Readonly<Record<string, readonly [part: string, film: string, rest?: string]>> = {
  "connected.guided_setup": [SETUP, "Show the whole setup, from the first screen to a working connection."],
  "connected.oauth.u2m": [SETUP, "Show a person signing in to Databricks with OAuth from the product.", "Sign-in uses PKCE or token federation"],
  "connected.oauth.m2m": [SETUP, "Show the service principal in the connection settings, with OAuth client credentials or workload identity federation, and the connection working."],
  "connected.named_connector": [SETUP, "Show Databricks as its own choice in the connector list, and set it up from there."],
  "connected.named_connector.lakebase": [SETUP, "Show Lakebase as its own choice in the connector list, apart from PostgreSQL and Databricks."],
  "connected.telemetry.set_by_product": [SETUP, "Show that the setup never asks the customer for the User-Agent.", "Where the product sets its User-Agent, with a different value for each product"],
  "connected.oauth.token_care": [SETUP, "Show a customer disconnecting the product.", "How tokens are stored, refreshed, kept out of logs and revoked"],
  "connected.uc.namespace": [DATA, "Show the product using catalog.schema.table names, and a user without access being refused."],
  "connected.uc.least_privilege": [DATA, "Show the product working for a user who is not an admin.", "The list of permissions a customer grants"],
  "connected.uc.metadata": [DATA, "Show what the product reads from Unity Catalog, and what it writes back, such as tags or lineage."],
  "connected.uc.staging": [DATA, "Show where the product puts files on their way in or out."],
  "connected.uc.managed_tables": [DATA, "Show a table the product creates, and in Databricks that it is a managed table."],
  "connected.lakebase.access": [DATA, "Show the product connecting to Lakebase with OAuth, and no manual step.", "Lakebase projects are created only through the management APIs"],
  "connected.iceberg.catalog": [DATA, "Show the product using the Iceberg REST Catalog on a managed Iceberg table.", "Iceberg access uses OAuth and vended credentials"],
  "connected.bi.warehouse": [PURPOSE, "Show the product querying a SQL warehouse, and waiting for one that is starting.", "The page that recommends serverless for BI"],
  "connected.bi.metric_views": [PURPOSE, "Show a metric view in the product, with its measures and their types."],
  "connected.transform.in_place": [PURPOSE, "Show a transformation running in Databricks."],
  "connected.reverse_etl.warehouse": [PURPOSE, "Show the query that reads the data from a SQL warehouse.", "The page that recommends a serverless warehouse for delivering data"],
  "connected.orchestrate.api": [PURPOSE, "Show the product starting a Databricks job and reading its result."],
  "connected.security.policies": [PURPOSE, "Show a policy made in the product, and the same policy in Unity Catalog, using governed tags."],
  "connected.privacy.in_place": [PURPOSE, "Show data being protected in Databricks, on a serverless SQL warehouse."],
  "connected.genie.attribution": [GENIE, "Show a Genie answer in your product with its Explore in Genie link, or with “Powered by Genie” and a link to the source."],
  "connected.genie.links": [GENIE, "Show a Genie answer that contains a link, and open the link."],
  "connected.genie.branding": [GENIE, "Show the name “Databricks Genie”, its logo and “Powered by Genie” in the settings and connection screens.", "The Genie name and logo in listings and documents"],
  "connected.genie_mcp": [GENIE, "Show the agent answering a question through the Genie MCP."],
  "connected.genie_mcp.per_user": [GENIE, "Show two people with different access asking the same question and getting different answers."],
  "connected.guardrail.contract": [GUARDRAIL, "Show one request being allowed and one being denied, with their timing, and the OAuth client in the connection."],
  "connected.guardrail.workspace": [GUARDRAIL, "Show the connection, the external policy in Enforce mode and a blocked request in AI Playground."],
  "built_on.deployment.app_login": [ENTER, "Show how a customer gets into the product.", "The reason, if customers use Databricks directly"],
  "built_on.auth.users": [ENTER, "Show a person signing in, and arriving at their own company's data.", "How a person is matched to a customer"],
  "built_on.tenant_isolation": [ENTER, "Show one customer trying to see another customer's data, and failing.", "How customers are kept apart"],
  "built_on.core_platform": [RUNS, "Show the parts of the product that run on Databricks, beyond model calls."],
  "built_on.unity_catalog": [RUNS, "Show the product's production data in Unity Catalog as managed tables, with its access rules."],
  "built_on.cost_tags": [RUNS, "Show the tags on your Databricks resources, or a cost report split by customer."],
  "built_on.genie.attribution": [GENIE, "Show a Genie answer in your product with its Explore in Genie link, or with “Powered by Genie” and a link to the source."],
  "built_on.genie.branding": [GENIE, "Show the name “Databricks Genie” and its logo wherever the product mentions it."],
  "built_on.genie_mcp": [GENIE, "Show the agent answering a question through the Genie MCP."],
  "mcpm.server_auth": [SERVER, "Show the server's address and the OAuth settings used to connect to it."],
  "mcpm.connection": [SERVER, "Show the server registered in Unity Gateway as an existing MCP server."],
  "mcpm.playground": [TOOLS, "Show each tool being called in AI Playground, with its result."],
  "mcpm.hosted_model": [TOOLS, "Show a model hosted by Databricks choosing and calling your tools, from start to finish."],
  "delta_sharing.privileges": [SHARE, "Show that your user holds CREATE SHARE and CREATE RECIPIENT, or creates both without an error."],
  "delta_sharing.test_share": [SHARE, "Show the validation share being created, with at least one table in it."],
  "delta_sharing.recipient": [ACCESS, "Show the recipient being created, with the sharing identifier from Databricks' validation page."],
  "delta_sharing.grant": [ACCESS, "Show SELECT on the share being granted to the recipient, and the grant."],
  "delta_sharing.guided_setup": [INSIDE, "Show a customer setting up sharing in your product's own screens, from start to finish."],
  "delta_sharing.patterns": [INSIDE, "Show a receiver signing in and being given access.", "Which sharing pattern you use"],
};

/** The recording itself: the whole, and no part of it. */
const WHOLE: Readonly<Record<string, string>> = {
  "connected.demo": "Show the product being connected to Databricks, then used.",
  "built_on.demo": "Show a walkthrough of the platform: its architecture, and what a customer sees.",
  "mcpm.demo": "Show the server being connected in Databricks, then its tools being called.",
  "delta_sharing.demo": "Show the share and the recipient being created, and the shared table.",
};

/** A question with no answer, as the beginning of what to film. */
const WHEN: Readonly<Record<string, string>> = {
  has_users: "If people sign in to Databricks through it",
  runs_unattended: "If it connects with no person signed in",
  has_connector_list: "If it has a list of connectors",
  touches_data: "If it reads, writes or manages data in Databricks",
  writes_data: "If it loads data into Databricks",
  stages_files: "If it stages files",
  uses_lakebase: "If it uses Lakebase",
  uses_iceberg: "If it uses the Iceberg REST Catalog",
  uses_genie: "If it shows answers from Genie",
  uses_genie_one: "If it uses Genie One",
  is_agent: "If it is an AI agent, or a chat that acts for its users",
  is_guardrail: "If it is a guardrail that Databricks calls",
  is_bi: "If it is a BI or analytics product",
  uses_metric_views: "If it reads metric views",
  is_transform: "If it transforms data in Databricks",
  is_reverse_etl: "If it moves data from Databricks to other systems",
  is_orchestrator: "If it schedules or runs Databricks jobs",
  is_data_security: "If it manages who may see which data",
  is_data_privacy: "If it encrypts or tokenizes data",
  embeds_sharing: "If sharing is built into your product",
};

/** What most products have to answer for, in the order to ask. The rest is asked in the full checklist. */
const COMMON = ["has_users", "touches_data", "uses_genie", "runs_unattended", "writes_data", "is_agent", "embeds_sharing"];

const settled = (i: ChecklistItem) => i.status === "verified" || i.status === "not_applicable" || i.status === "databricks";
const demoShows = (i: ChecklistItem) => !settled(i) && i.unmet.some((group) => group.includes("demo"));
/** Nothing else proves it: what is not recorded now needs a second recording. */
export const onlyRecorded = (i: ChecklistItem) => i.unmet.some((group) => group.every((s) => s === "demo"));
/** What applies, then must-haves, then what only a recording can show. */
const rank = ({ item, when }: Shot) => (when ? 4 : 0) + (item.must_pass ? 0 : 2) + (onlyRecorded(item) ? 0 : 1);

/**
 * At most three questions whose no makes the plan shorter: the ones for most products. A rare one
 * is asked only if the description names it without a clear yes. A clear yes is not asked at all.
 */
export function recordingQuestions(view: ValidationView): Fact[] {
  const place = (f: Fact) => (namedIn(f.fact_id, view) ? -1 : COMMON.indexOf(f.fact_id));
  return view.facts
    .filter((f) => f.value === null && mention(f.fact_id, view) === null && view.items.some((i) => demoShows(i) && i.applies_when.includes(f.fact_id)))
    .filter((f) => namedIn(f.fact_id, view) || COMMON.includes(f.fact_id))
    .sort((a, b) => place(a) - place(b))
    .slice(0, GROUP);
}

export function recordingPlan(view: ValidationView): RecordingPlan {
  const said = new Map(view.facts.filter((f) => f.value === null).map((f) => [f.fact_id, mention(f.fact_id, view)]));
  const plan: RecordingPlan = { whole: null, parts: [], elsewhere: [], elsewhereOpen: false, words: [] };
  const parts = new Map<string, Shot[]>(ORDER.map((title) => [title, []]));
  const words = new Set<string>();
  const proveWith = (sources: readonly ProofSource[], title: string) => {
    const how = either(sources.map((s) => SOURCE[s]));
    const same = plan.elsewhere.find((e) => e.how === how);
    if (same) same.titles.push(title);
    else plan.elsewhere.push({ how, titles: [title] });
  };
  for (const item of view.items) {
    if (settled(item)) continue;
    const open = view.facts.find((f) => item.applies_when.includes(f.fact_id) && said.get(f.fact_id) === null);
    const others = [...new Set(item.unmet.flat())].filter((s) => s !== "demo");
    if (!demoShows(item)) {
      if (others.length === 0) continue; // the partner confirms it: nothing to show
      if (item.item_id.endsWith(".diagram")) continue; // the next step asks for it, and it is needed
      if (open) {
        plan.elsewhereOpen = true;
        continue;
      }
      proveWith(others, item.title);
      continue;
    }
    if (Object.hasOwn(WHOLE, item.item_id)) {
      plan.whole = WHOLE[item.item_id];
      continue;
    }
    const [part, film, rest] = Object.hasOwn(FILM, item.item_id) ? FILM[item.item_id] : [OTHER_PART, item.ask];
    parts.get(part)!.push({ item, film, when: open ? (WHEN[open.fact_id] ?? `If yes to “${open.question}”`) : null });
    if (rest && others.length > 0) {
      if (open) plan.elsewhereOpen = true;
      else proveWith(others, rest);
    }
    if (open) continue;
    for (const id of item.applies_when) {
      const word = said.get(id)?.word;
      if (word) words.add(word.toLowerCase());
    }
  }
  plan.parts = [...parts].filter(([, shots]) => shots.length > 0).map(([title, shots]) => ({ title, shots: shots.sort((a, b) => rank(a) - rank(b)) }));
  plan.words = [...words];
  return plan;
}

/** How to cut it into clips, and a length at which all of them fit in what is left. */
export function clipsInWords(parts: readonly Part[], left: number | null): string {
  const each = left === null ? 0 : Math.min(3, Math.floor(left / 60 / parts.length));
  const fits = parts.some((p) => p.shots.every((s) => s.when));
  return `Record one short clip for each part${fits ? " that fits your product" : ""}.${each > 0 ? ` At ${each} ${each === 1 ? "minute" : "minutes"} each, all of them stay inside the limit.` : ""}`;
}

/** 24 MB at 1 Mbit/s is a little over three minutes. */
export const EXPORT = `${megabytes(UPLOADS.demo.max)} is about 3 minutes at 1 Mbit/s, so export at 720p. Keep passwords, tokens and customer data off the screen.`;
/** Of what a video cannot show. The diagram is not in it: that one is needed (#567). */
export const LATER = "You can share these later. You do not need to.";
/** What depends on a question without an answer, under one line of its own (#512). */
export const ONLY_IF = "Only if your product does this";

/** The shots with the condition said once. */
function byCondition(shots: readonly Shot[]): { when: string | null; shots: Shot[] }[] {
  const groups = new Map<string | null, Shot[]>();
  for (const s of shots) groups.set(s.when, [...(groups.get(s.when) ?? []), s]);
  return [...groups].map(([when, all]) => ({ when, shots: all }));
}

/** The parts with what applies for sure, and apart from them what may not. */
export const surely = (parts: readonly Part[]): Part[] => parts.map((p) => ({ ...p, shots: p.shots.filter((s) => !s.when) })).filter((p) => p.shots.length > 0);
export const maybe = (parts: readonly Part[]): { when: string; shots: Shot[] }[] =>
  byCondition(parts.flatMap((p) => p.shots.filter((s) => s.when))).map(({ when, shots }) => ({ when: when!, shots }));

/** The plan as plain text, for whoever makes the recording. */
export function planText(plan: RecordingPlan, view: ValidationView): string {
  const line = (s: Shot) => `- ${s.film}${s.item.must_pass ? "" : " (Good to have.)"}${onlyRecorded(s.item) ? " (Only a recording can show this.)" : ""}`;
  const ifs = maybe(plan.parts);
  const together = view.demo_limit_s === null ? "" : ` All clips together: up to ${lengthInWords(view.demo_limit_s)}.`;
  return [
    `What to record for ${nameText(view.product_name)}`,
    [
      plan.whole,
      plan.parts.length > 0 && clipsInWords(plan.parts, view.demo_left_s),
      `Each clip: ${UPLOADS.demo.types}, up to ${megabytes(UPLOADS.demo.max)}.${together}`,
      EXPORT,
    ].filter(Boolean).join("\n"),
    ...surely(plan.parts).map((p, n) => `${n + 1}. ${p.title}\n${p.shots.map(line).join("\n")}`),
    ...(ifs.length ? [`${ONLY_IF}\n${ifs.map((g) => `${g.when}:\n${g.shots.map((s) => `  ${line(s)}`).join("\n")}`).join("\n")}`] : []),
    ...(plan.elsewhere.length ? [`A video cannot show these. ${LATER}\n${plan.elsewhere.map((e) => `- With ${e.how}: ${e.titles.join("; ")}`).join("\n")}`] : []),
  ].join("\n\n");
}
