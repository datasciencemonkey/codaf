import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useSyncExternalStore } from "react";
import type { Fact } from "../api/validations";
import { usePage } from "./page";

/**
 * What the partner has chosen or typed and not saved yet, by validation (#511). The page keeps the stage
 * on screen while there is any, and what was in the next step is not lost when that step changes.
 */

/**
 * A yes or no that is not saved yet. `by`: the form it was made in, "" while it is in none. `left`: the next step
 * asked it and changed before it was saved, so another form takes it over, with its reason.
 */
export interface Choice {
  value: boolean;
  by: string;
  left?: boolean;
  reason?: string;
}
export type Choices = Readonly<Record<string, Choice>>;

/** The next step: its forms go when the server moves on, not when the partner does. */
export const InStep = createContext(false);

const choices = new Map<string, Choices>();
/** Forms with something typed. `left`: the form was in the step, which has changed. */
const forms = new Map<string, Map<object, { name: string; left: boolean }>>();
const listeners = new Set<() => void>();
const NONE: Choices = {};

const listen = (heard: () => void) => {
  listeners.add(heard);
  return () => void listeners.delete(heard);
};
const tell = () => listeners.forEach((heard) => heard());

const choicesOf = (id: string) => choices.get(id) ?? NONE;

function put(id: string, next: Choices) {
  choices.set(id, next);
  tell();
}

export const choose = (id: string, factId: string, value: boolean, by: string) => put(id, { ...choicesOf(id), [factId]: { value, by } });

/** Takes away the choice for a question, if it is still the one made in this form. */
export function drop(id: string, factId: string, by: string) {
  if (choicesOf(id)[factId]?.by !== by) return;
  const { [factId]: _, ...rest } = choicesOf(id);
  put(id, rest);
}

/** The step with this form is gone: its choice waits for the next form with this question. */
export function leave(id: string, factId: string, by: string, reason: string) {
  const choice = choicesOf(id)[factId];
  if (choice?.by === by) put(id, { ...choicesOf(id), [factId]: { value: choice.value, by: "", left: true, reason } });
}

export function takeOver(id: string, factIds: readonly string[], by: string) {
  const mine = Object.entries(choicesOf(id)).map(([f, c]) => [f, factIds.includes(f) ? { ...c, by } : c] as const);
  put(id, Object.fromEntries(mine));
}

export const useChoices = (id: string) => useSyncExternalStore(listen, useCallback(() => choicesOf(id), [id]));

/** Everything that was left behind. For a page that opens; `all`: also choices that nobody took over. */
export function forgetLeft(id: string, all = false) {
  for (const [form, { left }] of forms.get(id) ?? []) if (left) forms.get(id)!.delete(form);
  if (all) choices.delete(id);
}

/**
 * True while something on the page is not saved. A question that the step has left waits under Prove, so it counts
 * only there, and only while it has no answer.
 */
export function useAnyUnsaved(id: string, facts: readonly Fact[], prove: boolean): boolean {
  return useSyncExternalStore(listen, () =>
    (forms.get(id)?.size ?? 0) > 0 ||
    Object.entries(choicesOf(id)).some(([factId, { left }]) => !left || (prove && facts.some((f) => f.fact_id === factId && f.value === null)))
  );
}

/**
 * For a form: `touch` once something is typed, `clear` once it is saved or given up. `name`: the text is kept under it.
 * `stays`: if the step with this form changes, another form below has the text, so it still counts.
 */
export function useUnsaved(name = "", stays = false) {
  const { id } = usePage();
  const inStep = useContext(InStep);
  const form = useRef({});
  useEffect(() => {
    const me = form.current;
    return () => {
      const mine = forms.get(id)?.get(me);
      if (!mine) return;
      if (inStep && stays) mine.left = true;
      else forms.get(id)!.delete(me);
      tell();
    };
  }, [id, inStep, stays]);
  return useMemo(() => ({
    touch() {
      if (forms.get(id)?.has(form.current)) return;
      forms.set(id, (forms.get(id) ?? new Map()).set(form.current, { name, left: false }));
      tell();
    },
    clear() {
      for (const [f, { name: other, left }] of forms.get(id) ?? []) if (f === form.current || (left && name && other === name)) forms.get(id)!.delete(f);
      tell();
    },
  }), [id, name]);
}
