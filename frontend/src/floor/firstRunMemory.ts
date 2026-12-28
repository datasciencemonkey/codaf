/** What this browser remembers of the first-run tutorial (spec §2.9): it began here, or it is over. */
export type FirstRunMemory = "started" | "done" | null;

/** Spec §2.9: once the tutorial ends or is skipped it never returns in this browser. */
export const FIRST_RUN_DONE_KEY = "pf-first-run-done";
/** The tutorial began in this browser, so its own first run does not count as "already had runs". */
export const FIRST_RUN_STARTED_KEY = "pf-first-run-started";

export function readFirstRunMemory(): FirstRunMemory {
  try {
    if (window.localStorage.getItem(FIRST_RUN_DONE_KEY)) return "done";
    if (window.localStorage.getItem(FIRST_RUN_STARTED_KEY)) return "started";
  } catch {
    // Storage unavailable: the tutorial shows only while the install has no runs
  }
  return null;
}
