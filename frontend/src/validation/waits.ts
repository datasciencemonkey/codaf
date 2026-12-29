import type { ChecklistItem, NotCompared, ValidationView, Work } from "../api/validations";
import { nameText, NOT_A_FILE, titlesOf } from "./words";

/**
 * What the background work of a check waits for (#379), from the open validation alone. The next
 * step says the one thing that holds the owner up; this is for what it does not say.
 */

const PART: Readonly<Record<Work["kind"], "show" | "prove">> = {
  check_file: "show",
  read_demo: "show",
  propose_track: "show",
  match_evidence: "prove",
  read_diagram: "prove",
  repo_review: "prove",
  log_check: "prove",
};

const WHAT: Readonly<Record<Work["kind"], string>> = {
  check_file: "Checking your file",
  read_demo: "Reading your demo",
  propose_track: "Suggesting your partner type",
  match_evidence: "Comparing your evidence",
  read_diagram: "Reading your diagram",
  repo_review: "Reading your code",
  log_check: "Searching your logs",
};

/** How the server's words for a pause begin (`_trying_again`); a test holds this to them. */
export const SUBJECT: Readonly<Partial<Record<Work["kind"], string>>> = {
  check_file: "Checking your file",
  read_demo: "Reading your demo",
  match_evidence: "Comparing your evidence",
  read_diagram: "Comparing your evidence",
  repo_review: "Comparing your evidence",
  log_check: "Comparing your evidence",
};

/** What the server says when only the owner's sign-in is missing, alone or after another wait. */
export const SIGNED_OUT = "Your sign-in to Databricks has expired, so this is paused.";

const NO_ACCESS = "You do not have the access it needs.";
const NO_WAREHOUSE = "No SQL warehouse was running.";
const TOO_SLOW = "Your logs took too long to answer.";
/** Why one item's logs could not be checked. The contract gives only the code. */
const WHY: Readonly<Record<string, string>> = {
  needs_grant: NO_ACCESS,
  permission_denied: NO_ACCESS,
  no_running_warehouse: NO_WAREHOUSE,
  warehouse_not_running: NO_WAREHOUSE,
  invalid_warehouse: "The SQL warehouse in the settings cannot be used.",
  table_not_found: "A log table it reads is not there.",
  statement_timeout: TOO_SLOW,
  timeout: TOO_SLOW,
};
const WAREHOUSE: readonly string[] = ["no_running_warehouse", "warehouse_not_running"];
const whyNot = (code: string) => (Object.hasOwn(WHY, code) ? WHY[code] : "Your logs could not be read this time.");

export interface Waits {
  /** What is paused, in words, and when the app goes on by itself. */
  retries: { what: string; at: string }[];
  /** When the logs, which had nothing yet, are searched again. */
  logsAt: string | null;
  /** The logs keep that time, so a press would search nothing. Not when an item failed: that one is searched at once. */
  logsHeld: boolean;
  /** What to ask an admin for, each once. */
  needs: string[];
  /** Items that could not be checked, by reason. */
  unchecked: { why: string; titles: string[] }[];
}

/** Nothing is said of a time that cannot be read. */
const isTime = (at: string | null) => at !== null && Number.isFinite(Date.parse(at));

/** Something is left to compare, but nothing is being compared now. */
export const comparisonPaused = (view: ValidationView) =>
  view.comparison !== null && !current(view).some((w) => PART[w.kind] === "prove" && (w.state === "ready" || w.state === "running"));

/** The newest row of each piece of work, on files that still count. */
function current(view: ValidationView): Work[] {
  const latest = new Map<string, Work>();
  for (const w of view.work) latest.set(`${w.kind}:${w.file_id}`, w);
  const gone = new Set(view.files.filter((f) => f.state === "removed" || f.state === "rejected").map((f) => f.file_id));
  return [...latest.values()].filter((w) => w.state !== "cancelled" && !(w.file_id && gone.has(w.file_id)));
}

/** Why this item's logs could not be checked, unless something else settled it since. */
export function whyUnchecked(view: ValidationView, item: ChecklistItem): string | null {
  if (item.status === "verified" || item.status === "not_applicable") return null;
  // While it is tried again, the answers of the time before say nothing
  const failed = current(view).filter((w) => w.state !== "ready" && w.state !== "running").flatMap((w) => w.failed_items ?? []);
  const code = failed.find((f) => f.item_id === item.item_id)?.error_code;
  return code === undefined ? null : whyNot(code);
}

/** The step asks for "Check again" itself, or the server added that to a wait for something else. */
export const asksToCheck = ({ next_step: { code, text } }: ValidationView) =>
  code === "check_again" || (code.startsWith("wait_for_") && /\bcheck again\.$/.test(text));

/** The words of the step ask for "Check again", so the page has to have it (#531), here or under Prove. */
export const namesCheck = ({ next_step: { text } }: ValidationView) => /\bcheck again\b/i.test(text);

/** The logs speak against this item. Another search is what clears it, and Check starts one also while the logs wait for other items. */
export const logsAgainst = (item: ChecklistItem) => item.evidence.some((e) => e.source === "log" && e.answer === "contradicts");

/** A press on "Check my logs" would search nothing for this item before the time the server has set. */
export const logsHeldFor = (view: ValidationView, item: ChecklistItem) => waitsOf(view, "prove").logsHeld && !logsAgainst(item);

export function waitsOf(view: ValidationView, part: "show" | "prove"): Waits {
  const { item_id: asked } = view.next_step;
  const rows = current(view).filter((w) => PART[w.kind] === part);
  // Said by the step already, or the step asks for it to be started again now
  const said = asksToCheck(view) ? rows : told(view);
  const paused = rows.filter((w) => w.state === "waiting" && isTime(w.tries_again_at)).sort((a, b) => Date.parse(a.tries_again_at!) - Date.parse(b.tries_again_at!));
  const quiet = paused.find((w) => !w.error_code);
  const retries = new Map<string, string>();
  for (const w of paused) {
    if (!w.error_code || said.includes(w)) continue;
    const what = WAREHOUSE.includes(w.error_code) ? "No SQL warehouse is running, so your logs were not searched. Start one." : `${WHAT[w.kind]} hit a temporary problem. You don't need to do anything.`;
    if (!retries.has(what)) retries.set(what, w.tries_again_at!);
  }
  // Being tried right now: what it needed before may be there
  const stopped = rows.filter((w) => w.state === "failed" || (w.state === "waiting" && w.error_code));
  const unchecked = new Map<string, string[]>();
  for (const item of part === "prove" ? view.items : []) {
    const why = item.item_id === asked ? null : whyUnchecked(view, item);
    if (why) unchecked.set(why, [...(unchecked.get(why) ?? []), item.title]);
  }
  return {
    retries: [...retries].map(([what, at]) => ({ what, at })),
    logsAt: quiet?.tries_again_at ?? null,
    logsHeld: quiet !== undefined && !quiet.failed_items?.length,
    needs: [...new Set(stopped.flatMap((w) => (w.needs ? [w.needs] : [])))],
    unchecked: [...unchecked].map(([why, titles]) => ({ why, titles })),
  };
}

/** The rows whose pause the step's own words tell. The server may add it to another wait. */
function told(view: ValidationView): Work[] {
  const { text } = view.next_step;
  return current(view).filter((w) => w.state === "waiting" && w.error_code && isTime(w.tries_again_at) && SUBJECT[w.kind] && text.includes(`${SUBJECT[w.kind]} hit a temporary problem`));
}

/** When the step itself is paused by a temporary problem, which its words then say: the next try. */
export function stepRetriesAt(view: ValidationView): string | null {
  return told(view).map((w) => w.tries_again_at!).sort((a, b) => Date.parse(a) - Date.parse(b))[0] ?? null;
}

const FROM: Readonly<Record<NotCompared["source"], readonly Work["kind"][]>> = {
  demo: ["match_evidence"],
  document: ["match_evidence", "read_diagram"],
  diagram: ["read_diagram"],
  repo: ["repo_review"],
  log: ["log_check"],
  partner: [],
};

/**
 * Evidence that was not compared with some items, and that nothing is working on. The server lists
 * what is only not compared yet as well, and what waits to be tried again: that is no gap.
 */
export function gapsOf(view: ValidationView): { key: string; what: string; why: string; titles: string[] }[] {
  const active = current(view).filter((w) => ["ready", "running", "waiting"].includes(w.state));
  return (view.not_compared ?? []).flatMap((n) => {
    if (active.some((w) => FROM[n.source].includes(w.kind) && (n.file_id === null || w.file_id === n.file_id))) return [];
    // An item whose logs failed is listed with its own reason
    const told = n.source === "log" ? view.items.filter((i) => whyUnchecked(view, i)).map((i) => i.item_id) : [];
    const titles = titlesOf(n.item_ids.filter((id) => !told.includes(id)), view.items);
    const file = view.files.find((f) => f.file_id === n.file_id);
    const what = file ? nameText(file.name) : NOT_A_FILE[n.source];
    return titles.length ? [{ key: `${n.source}:${n.file_id}:${n.why}`, what, why: n.why, titles }] : [];
  });
}

/** "at about 2:05 PM", with the day when it is not today, and the date from a week on. */
export function atAbout(at: string, now = new Date()): string {
  const due = new Date(at);
  if (due.getTime() <= now.getTime()) return "in a moment";
  const time = due.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const days = Math.round((new Date(due).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 86_400_000);
  if (days === 0) return `at about ${time}`;
  // In English, as the sentence around it is
  return `on ${due.toLocaleDateString("en-GB", days < 7 ? { weekday: "long" } : { day: "numeric", month: "long" })} at about ${time}`;
}
