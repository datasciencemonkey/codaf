import { useCallback, useEffect, useMemo, useRef } from "react";
import { useApi } from "../api/context";
import type { RecordingPlan, ValidationView } from "../api/validations";
import { useReading } from "./useValidation";

export interface Script {
  /** For the answers that are on the page now. Null: not read yet, or not to be had. Never the one for older answers. */
  answer: RecordingPlan | null;
  failed: boolean;
  again(): void;
}

/** What the script is made from. Null: nothing was accepted yet, or nothing can be recorded any more. */
const madeFrom = (view: ValidationView | null) =>
  view?.track && view.cycle.is_open
    ? JSON.stringify([view.track, view.track_confirmed_at, view.cycle.cycle_id, view.facts.map((f) => [f.fact_id, f.value, f.answered_at])])
    : null;

/**
 * The partner's demo script (#568). It is read once for each set of answers, and not at every signal of a running check. After a
 * read that failed, the next signal tries again.
 */
export function usePlan(id: string, view: ValidationView | null): Script {
  const { validations } = useApi();
  const from = madeFrom(view);
  const now = useRef(from);
  now.current = from;
  const fetchIt = useCallback(async () => {
    const from = now.current;
    return { from, answer: await validations.getRecordingPlan(id) };
  }, [validations, id]);
  const { view: got, error, read } = useReading(fetchIt);
  const answer = from !== null && got?.from === from ? got.answer : null;
  useEffect(() => {
    if (from !== null && answer === null) read();
  }, [from, view, read]); // not the answer: one that came is no reason to read again
  return useMemo(() => ({ answer, failed: answer === null && error !== null, again: read }), [answer, error, read]);
}
