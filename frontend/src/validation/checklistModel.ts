import type { ChecklistItem, ProofSource } from "../api/validations";

/**
 * The checklist as a partner should meet it (#379): what needs attention first, a few at a time.
 * A checklist has up to 44 items; no screen shows them all unasked.
 */
export interface ItemGroup {
  id: "ask" | "fix" | "todo" | "told" | "found" | "databricks" | "out";
  title: string;
  note: string;
  items: ChecklistItem[];
  /** How many show before "Show more"; 0 keeps the group folded. */
  first: number;
}

const FIRST = 3;

/**
 * `current` is the item the next step is about: it is already at the top of the page. `doubtful`
 * are the questions nobody has answered: their items may not apply at all, so they come later.
 * `unanswered` are all of those, also the ones taken as a yes: while one is open, nothing is held
 * against its items (#455).
 * Once `sent`, no group asks for anything.
 */
export function checklistGroups(
  items: readonly ChecklistItem[],
  { current = null, doubtful = [], unanswered = [], sent = false }: { current?: string | null; doubtful?: readonly string[]; unanswered?: readonly string[]; sent?: boolean } = {}
): ItemGroup[] {
  const rank = (i: ChecklistItem) => (i.applies_when.some((f) => doubtful.includes(f)) ? 2 : 0) + (i.must_pass ? 0 : 1);
  const group = (id: ItemGroup["id"], title: string, note: string, first: number, take: (i: ChecklistItem) => boolean): ItemGroup => ({
    id, title, note, first,
    // Must-have items first; the sort keeps the checklist's own order otherwise
    items: items.filter((i) => i.item_id !== current && take(i)).sort((a, b) => rank(a) - rank(b)),
  });
  const is = (...statuses: ChecklistItem["status"][]) => (i: ChecklistItem) => statuses.includes(i.status);
  const bad = is("failed", "conflict");
  const asks = (i: ChecklistItem) => bad(i) && i.applies_when.some((f) => unanswered.includes(f));
  return [
    group("ask", "Answer first", "Something you showed speaks against these, but they may not apply to your product. Each has a question. For a must-have, you cannot send before you answer it.", FIRST, asks),
    group("fix", "Fix first", "Something you showed speaks against these. They stop you from sending.", FIRST, (i) => bad(i) && !asks(i)),
    group("todo", sent ? "Without evidence" : "Show next", sent ? "Nothing showed these when it was sent." : "Each one you show raises your score.", FIRST, is("open", "unclear", "shown", "partly")),
    group("told", "You told us", "Databricks will check these. They earn no points until something shows them.", 0, is("claimed")),
    group("found", "Evidence found", "Nothing more to do here.", 0, is("verified")),
    group("databricks", "Later, with Databricks", "Nothing to do now.", 0, is("databricks")),
    group("out", "Does not apply", "Your answers took these off the list. The partner engineer sees your reasons.", 0, is("not_applicable")),
  ].filter((g) => g.items.length > 0);
}

/** A way to show an item; `tell` is the partner's word for it. */
export type Way = ProofSource | "tell";

/** The easiest for a partner first: a clip shows the most and needs no access to anything. */
const EASIEST: readonly ProofSource[] = ["demo", "document", "diagram", "log", "repo"];

/**
 * The ways to show what this item still needs, easiest first. What speaks against it comes before
 * those: a new version of that is what it needs, whatever else shows it (#439).
 */
export function waysToShow(item: ChecklistItem): Way[] {
  if (item.who === "databricks" || item.status === "not_applicable" || item.status === "verified") return [];
  if (item.who === "partner_confirms") return ["tell"];
  const against = EASIEST.filter((s) => item.evidence.some((e) => e.answer === "contradicts" && e.source === s));
  const missing = new Set<ProofSource>(item.unmet.flat());
  return [...against, ...EASIEST.filter((s) => missing.has(s) && !against.includes(s)), "tell"];
}
