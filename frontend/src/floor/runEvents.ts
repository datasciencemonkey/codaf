import type { RunEventView, RunState } from "../api/types";
import { bayLabel } from "./runsModel";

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

const primitive = (v: unknown): v is string | number | boolean =>
  typeof v === "string" || typeof v === "number" || typeof v === "boolean";

/**
 * A line's text in plain words (#260). The server falls back to an event's data as JSON when it
 * has no text of its own (`floor_stream.row_view`), and live that put
 * `{"attempt": 2, "parent_run_id": "run_9549…"}` in the feed. The two attempt events name the
 * run they link to by its bay number when the Floor knows it (`bayOf`), else by its id; any other
 * JSON object reads as its fields ("sandbox name pf-run-08 · warm yes"), nested values left out.
 * Text that is not a JSON object is shown as it came. Still untrusted: rendered as text only.
 */
export function eventWords(e: RunEventView, bayOf: (runId: string) => number | null): string {
  const data = e.text.trimStart().startsWith("{") ? parse(e.text) : null;
  if (!isObject(data)) return e.text;
  const bay = (id: string) => {
    const seq = bayOf(id);
    return seq === null ? id : bayLabel(seq);
  };
  const run = (id: string) => `run ${bay(id)}`;
  const attempt = typeof data.attempt === "number" ? ` · attempt ${data.attempt}` : "";
  if (e.kind === "run_retried" && typeof data.parent_run_id === "string") return `Retry of ${run(data.parent_run_id)}${attempt}`;
  if (e.kind === "approvals_resumed" && typeof data.child_run_id === "string") return `Continued as ${run(data.child_run_id)}${attempt}`;
  const word = (v: string | number | boolean) => (v === true ? "yes" : v === false ? "no" : String(v));
  return Object.entries(data)
    .flatMap(([key, v]) => {
      // "parent_run_id": "run_9549…" reads "parent run 01"
      if (typeof v === "string" && key.endsWith("run_id")) return [`${key.slice(0, -3).replace(/_/g, " ")} ${bay(v)}`];
      const name = key.replace(/_/g, " ");
      if (primitive(v)) return [`${name} ${word(v)}`];
      if (Array.isArray(v) && v.length > 0 && v.every(primitive)) return [`${name} ${v.map(word).join(", ")}`];
      return [];
    })
    .join(" · ");
}
