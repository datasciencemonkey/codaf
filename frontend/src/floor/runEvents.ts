import type { RunEventView, RunState } from "../api/types";

/**
 * The contract run stream's frames (`GET /api/floor/runs/{id}/stream`, #220;
 * `shared/events.schema.json`), read as untrusted input (Floorplan S1, #209). A `run_event`
 * frame passes through as a `RunEventView`; anything else is shown exactly as received, with
 * `position` standing in for `seq`. Every string stays a string: the feed renders text nodes only.
 */

const GUARDRAILS = new Set(["hook_denied", "judge_blocked", "judge_flagged"]);
const RUN_STATES: ReadonlySet<string> = new Set<RunState>([
  "queued", "dispatched", "running", "publishing", "awaiting_input", "needs_human", "paused_auth",
  "in_review", "done", "failed", "cancelled", "closed_unmerged",
]);

type Json = Record<string, unknown>;
const isObject = (v: unknown): v is Json => typeof v === "object" && v !== null && !Array.isArray(v);

function parse(payload: string): unknown {
  try {
    return JSON.parse(payload);
  } catch {
    return null;
  }
}

function isFrame(v: Json): boolean {
  return (
    typeof v.seq === "number" &&
    typeof v.at === "string" &&
    typeof v.kind === "string" &&
    typeof v.text === "string" &&
    (v.guardrail === null || GUARDRAILS.has(String(v.guardrail)))
  );
}

export function readRunEvent(payload: string, position: number): RunEventView {
  const parsed = parse(payload);
  if (isObject(parsed) && isFrame(parsed)) {
    return {
      seq: parsed.seq as number,
      at: parsed.at as string,
      kind: parsed.kind as string,
      text: parsed.text as string,
      guardrail: parsed.guardrail as RunEventView["guardrail"],
    };
  }
  return { seq: position, at: "", kind: "line", text: payload, guardrail: null };
}

/** A `run_end` frame's state; null for a run that no longer exists, or a state this build does not know. */
export function readRunEnd(payload: string): RunState | null {
  const parsed = parse(payload);
  const state = isObject(parsed) ? parsed.state : null;
  return typeof state === "string" && RUN_STATES.has(state) ? (state as RunState) : null;
}
