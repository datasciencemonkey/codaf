import type { RunState, RunView } from "../api/types";
import { stateMarkOf, type MarkKind } from "./StateMark";

/**
 * What a run's state says, for every screen that names a run (#394): its number, its mark and
 * word, and whether it is working, waiting or in an open chat. Shared: it imports no developer
 * screen. The Floor's sections and rows are `floorModel.ts` and `runsModel.ts`.
 */

/**
 * As `RunView`'s section rule: needs_human is not one. Its latest attempt asks to be tried again
 * (`needs_you` "stopped", Needs you); once it was, it stays needs_human as history (#260).
 */
export const WORKING_STATES: ReadonlySet<string> = new Set([
  "queued",
  "dispatched",
  "running",
  "publishing",
  "awaiting_input",
  "paused_auth",
]);

/** Two or more digits, mono (spec §2.3). */
export const bayNumber = (seq: number | null | undefined) =>
  seq === null || seq === undefined ? null : String(seq).padStart(2, "0");

/** The states that wait on the owner, while `needs_you` says for what. */
export const WAITING: ReadonlySet<RunState> = new Set<RunState>(["awaiting_input", "needs_human", "paused_auth"]);

/** Open or closing: the worker is still up after the run's first task, until Close. */
export function chatLive(run: Partial<Pick<RunView, "chat">>): boolean {
  return run.chat?.state === "open" || run.chat?.state === "closing";
}

/**
 * A run's mark and word (spec §2.3). A waiting state reads "Waiting for you" only while the
 * server says something waits on the owner (`needs_you`), which is what the Next line counts
 * (#260). Without it, a needs_human run was tried again (the retry route leaves the parent in
 * that state; the new attempt carries on), and an awaiting_input one was answered or fully
 * decided and resumes as a new attempt on the worker's next tick.
 */
export function runMark(run: Pick<RunView, "state" | "needs_you"> & Partial<Pick<RunView, "chat" | "pr">>): { mark: MarkKind; word: string } {
  // An open chat (#316) is what its run left: a chat with no changes reads needs_human live
  if (chatLive(run)) return run.pr ? stateMarkOf("in_review") : { mark: "queued", word: "No changes" };
  if (!WAITING.has(run.state) || run.needs_you !== null) return stateMarkOf(run.state);
  return run.state === "needs_human" ? { mark: "stopped", word: "Stopped" } : { mark: "starting", word: "Resuming" };
}
