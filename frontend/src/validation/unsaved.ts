import { createContext, useContext, useLayoutEffect, useMemo, useRef, useSyncExternalStore } from "react";
import type { Fact, ValidationView } from "../api/validations";
import type { Way } from "./checklistModel";
import { usePage } from "./page";

/**
 * What the partner has chosen or typed and not saved yet, by validation (#511). The rule: it is never out of sight without a
 * line that names it. What is in a form on screen keeps its stage on screen. What has no form on screen any more, because the
 * step changed or another stage was pressed, is named under the stages (`UnsavedLine`) until it is saved or given up.
 */

/** Where a text can be written on, once its form is gone. */
export type Place =
  | { kind: "item"; item: string; way: Way }
  | { kind: "describe" | "pasted" }
  /** One that was kept before #567 names no point. */
  | { kind: "moment"; point?: string }
  | { kind: "share"; way: "repo" | "log" }
  | { kind: "answer"; question: string };

/** `by`: the form a choice was made in, "" while it is in none: then the next form with its question takes it over, with its reason. */
export interface Choice {
  value: boolean;
  by: string;
  reason?: string;
  /** As in `Kept`. */
  saving?: boolean;
}
export type Choices = Readonly<Record<string, Choice>>;

interface Kept {
  name: string;
  place: Place;
  /** Its form went while something was being saved, so this may be saved already: the page can hear of a save before its reply. */
  saving?: boolean;
}

const choices = new Map<string, Choices>();
/** The forms on screen with something typed, each with what would be kept of it. */
const forms = new Map<string, Map<object, () => Omit<Kept, "saving"> | null>>();
/** The kept texts with no form on screen. Remembered like the texts themselves: a reload loses neither. */
const texts = new Map<string, readonly Kept[]>();
/** Saves without an answer yet. */
const writes = new Map<string, number>();
const NONE: Choices = {};
let version = 0;
const listeners = new Set<() => void>();

const listen = (heard: () => void) => {
  listeners.add(heard);
  return () => void listeners.delete(heard);
};
const tell = () => {
  version += 1;
  listeners.forEach((heard) => heard());
};
const useAll = () => useSyncExternalStore(listen, () => version);

const isSaving = (id: string) => (writes.get(id) ?? 0) > 0;

/** Around every write: until it is answered nobody can say that what went with its form is not saved. */
export async function whileSaving<T>(id: string, work: Promise<T>): Promise<T> {
  writes.set(id, (writes.get(id) ?? 0) + 1);
  try {
    return await work;
  } finally {
    // The form that saved takes its text off the list first
    window.setTimeout(() => {
      writes.set(id, writes.get(id)! - 1);
      tell();
    }, 0);
  }
}

const draftKey = (name: string) => `pf-val-draft:${name}`;
const listKey = (id: string) => `pf-val-left:${id}`;

function session<T>(use: (storage: Storage) => T, without: T): T {
  try {
    return use(window.sessionStorage);
  } catch {
    return without; // Storage unavailable: it holds until a reload
  }
}

export const draftOf = (name: string) => session((s) => s.getItem(draftKey(name)), null);
export const keepDraft = (name: string, text: string) => session((s) => s.setItem(draftKey(name), text), undefined);
export const forgetDraft = (name: string) => session((s) => s.removeItem(draftKey(name)), undefined);

function textsOf(id: string): readonly Kept[] {
  if (!texts.has(id)) {
    let found: unknown = null;
    try {
      found = JSON.parse(session((s) => s.getItem(listKey(id)), null) ?? "[]");
    } catch {
      // Not ours
    }
    texts.set(id, Array.isArray(found) ? (found as Kept[]) : []);
  }
  return texts.get(id)!;
}

/** A reload takes the forms away without a word: what is in them is on the list of the page that comes. */
globalThis.addEventListener?.("pagehide", () =>
  forms.forEach((mine, id) => {
    const kept = [...mine.values()].flatMap((of) => of() ?? []);
    const others = textsOf(id).filter((t) => !kept.some((k) => k.name === t.name));
    if (kept.length > 0) session((s) => s.setItem(listKey(id), JSON.stringify([...others, ...kept])), undefined);
  })
);

function putTexts(id: string, next: readonly Kept[]) {
  texts.set(id, next);
  session((s) => (next.length ? s.setItem(listKey(id), JSON.stringify(next)) : s.removeItem(listKey(id))), undefined);
  tell();
}

const choicesOf = (id: string) => choices.get(id) ?? NONE;

function put(id: string, next: Choices) {
  choices.set(id, next);
  tell();
}

export const choose = (id: string, factId: string, value: boolean, by: string) => put(id, { ...choicesOf(id), [factId]: { value, by } });

/** Takes away the choice for a question, if it is still the one made in this form, or in none since. */
export function drop(id: string, factId: string, by: string) {
  const choice = choicesOf(id)[factId];
  if (!choice || ![by, ""].includes(choice.by)) return;
  const { [factId]: _, ...rest } = choicesOf(id);
  put(id, rest);
}

/** The form with this choice is gone, and nobody saved it or gave it up. */
export function leave(id: string, factId: string, by: string, reason: string) {
  const choice = choicesOf(id)[factId];
  if (choice?.by === by) put(id, { ...choicesOf(id), [factId]: { value: choice.value, by: "", reason, saving: isSaving(id) } });
}

export function takeOver(id: string, factIds: readonly string[], by: string) {
  put(id, Object.fromEntries(Object.entries(choicesOf(id)).map(([f, c]) => [f, factIds.includes(f) ? { ...c, by, saving: false } : c])));
}

export function useChoices(id: string): Choices {
  useAll();
  return choicesOf(id);
}

/** For a page that opens: choices last as long as the page, texts as long as the tab. */
export const forgetChoices = (id: string) => void choices.delete(id);

const stillAsked = (facts: readonly Fact[], factId: string) => facts.some((f) => f.fact_id === factId && f.value === null);

/**
 * True while a form has something that is not saved. One in the step goes with the step, so it does not hold the stage for long.
 * With the full checklist open (`list`) a yes or no goes on in the questions there, so that one does.
 */
export function useHolds(id: string, facts: readonly Fact[], list: boolean): boolean {
  useAll();
  return (forms.get(id)?.size ?? 0) > 0 || Object.entries(choicesOf(id)).some(([f, { by }]) => by !== "" || (list && stillAsked(facts, f)));
}

export interface Left {
  key: string;
  /** Null: a yes or no, which is in the full checklist. */
  place: Place | null;
  /** For a choice: its question, and what was chosen. */
  chose?: { question: string; value: boolean };
  forget(): void;
}

/** One key for each place, whatever leads to it. */
export const placeKey = (p: Place) => [p.kind, "item" in p ? p.item : "", "way" in p ? p.way : "", "question" in p ? p.question : "", "point" in p ? p.point : ""].join(":");

/** Everything unsaved that has no form on screen. */
export function useLeft(id: string, view: ValidationView): Left[] {
  useAll();
  const kept = new Map<string, Left>();
  for (const { place, saving } of textsOf(id)) {
    if (saving && isSaving(id)) continue;
    const key = placeKey(place);
    kept.set(key, {
      key, place,
      forget() {
        const mine = textsOf(id).filter((t) => placeKey(t.place) === key);
        mine.forEach((t) => forgetDraft(t.name));
        putTexts(id, textsOf(id).filter((t) => !mine.includes(t)));
      },
    });
  }
  const chosen = view.facts.flatMap((f): Left[] => {
    const choice = choicesOf(id)[f.fact_id];
    return choice?.by === "" && f.value === null && !(choice.saving && isSaving(id))
      ? [{ key: f.fact_id, place: null, chose: { question: f.question, value: choice.value }, forget: () => drop(id, f.fact_id, "") }]
      : [];
  });
  return [...chosen, ...kept.values()];
}

/**
 * For a form: `touch` once something is typed, `clear` once it is saved or given up. `name` and `place`: the text is kept under
 * that name and can be written on there, so it is named while no form has it. `filled`: there is something to lose.
 */
export function useUnsaved(name = "", place: Place | null = null, filled = true) {
  const { id } = usePage();
  const form = useRef({});
  const now = useRef<() => Omit<Kept, "saving"> | null>(() => null);
  now.current = () => (name && place && filled ? { name, place } : null);
  // Before the page is drawn: a text is in a form or in the line, and never in both or in neither
  useLayoutEffect(() => {
    const me = form.current;
    const mine = () => forms.get(id) ?? forms.set(id, new Map()).get(id)!;
    const left = name !== "" && textsOf(id).some((t) => t.name === name);
    // Also with a text from before a reload, which nobody has touched since
    if (left || (name && filled)) mine().set(me, () => now.current());
    if (left) putTexts(id, textsOf(id).filter((t) => t.name !== name));
    else if (mine().has(me)) tell();
    return () => {
      if (!mine().delete(me)) return;
      const kept = now.current();
      if (kept) putTexts(id, [...textsOf(id).filter((t) => t.name !== name), { ...kept, saving: isSaving(id) }]);
      else tell();
    };
  }, [id, name]);
  return useMemo(() => ({
    touch() {
      if (forms.get(id)?.has(form.current)) return;
      forms.set(id, (forms.get(id) ?? new Map()).set(form.current, () => now.current()));
      tell();
    },
    clear() {
      forms.get(id)?.delete(form.current);
      // The page can move on before the reply to the save: then the form is gone, and its text on the list
      if (name && textsOf(id).some((t) => t.name === name)) putTexts(id, textsOf(id).filter((t) => t.name !== name));
      tell();
    },
  }), [id, name]);
}

/** A press on the line: the form that has the text next opens itself, and calls `done`. */
export interface Going {
  left: Left;
  done(): void;
}
export const GoingTo = createContext<Going | null>(null);

/** Runs `open` when the line leads here, before the page is drawn. */
export function useArrive(here: (left: Left) => boolean, open: (going: Going) => void) {
  const going = useContext(GoingTo);
  useLayoutEffect(() => {
    if (going && here(going.left)) open(going);
  }, [going]);
}

/** The field that was just opened gets the focus, once it is there. */
export const focusField = (box: () => Element | null | undefined) =>
  void window.setTimeout(() => {
    const at = box();
    const field = at?.querySelector<HTMLElement>("textarea, input:not([hidden]):not([type=radio]), input:checked") ?? (at instanceof HTMLElement ? at : null);
    field?.focus();
    field?.scrollIntoView?.({ block: "center" });
  }, 0);
