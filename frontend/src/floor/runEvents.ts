import type { RunEventView, RunState, UpdateMatter, UpdateSummary, WorkerMessageView, WorkerReplyView } from "../api/types";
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

/** An open chat's frames on the run stream (#312): each one a `codaf.events` row with its SSE id. */
export type ChatFrame =
  | { kind: "pr_updated"; at: string; pr: number; update: UpdateSummary | null }
  | { kind: "chat_closed"; at: string; reason: string }
  | { kind: "worker_message"; message: WorkerMessageView }
  | { kind: "worker_reply"; reply: WorkerReplyView };

export const CHAT_EVENTS = ["pr_updated", "chat_closed", "worker_message", "worker_reply"] as const;

const MATTERS: ReadonlySet<string> = new Set<UpdateMatter["kind"]>(["dependency", "migration", "ci", "deletion", "blocked_command"]);
const MESSAGE_STATES: ReadonlySet<string> = new Set<WorkerMessageView["state"]>(["sent", "delivered", "failed"]);
const str = (v: unknown): v is string => typeof v === "string";
const strOrNull = (v: unknown): v is string | null => v === null || typeof v === "string";

function readUpdate(v: unknown): UpdateSummary | null | undefined {
  if (v === null) return null;
  if (!isObject(v) || !str(v.at) || !strOrNull(v.done) || !strOrNull(v.you) || !Array.isArray(v.matters)) return undefined;
  const matters = v.matters.filter((m): m is UpdateMatter => isObject(m) && MATTERS.has(String(m.kind)) && str(m.text));
  if (matters.length !== v.matters.length) return undefined;
  return { at: v.at, done: v.done, you: v.you, matters: matters.map((m) => ({ kind: m.kind, text: m.text })) };
}

/** One of the chat's frames by its SSE event name, or null for anything this build can't read. */
export function readChatFrame(event: string, payload: string): ChatFrame | null {
  const d = parse(payload);
  if (!isObject(d)) return null;
  switch (event) {
    case "pr_updated": {
      const update = readUpdate(d.update);
      const pr = isObject(d.pr) ? d.pr.number : null;
      return str(d.at) && typeof pr === "number" && update !== undefined ? { kind: "pr_updated", at: d.at, pr, update } : null;
    }
    case "chat_closed":
      return str(d.at) && str(d.reason) ? { kind: "chat_closed", at: d.at, reason: d.reason } : null;
    case "worker_message":
      return str(d.message_id) && str(d.run_id) && str(d.text) && str(d.sent_at) && MESSAGE_STATES.has(String(d.state)) && strOrNull(d.reason)
        ? {
            kind: "worker_message",
            message: {
              message_id: d.message_id,
              run_id: d.run_id,
              text: d.text,
              sent_at: d.sent_at,
              state: d.state as WorkerMessageView["state"],
              reason: d.reason,
              // Where it came in (#346): a route this build can't name, or none, is no route
              via: d.via === "app" || d.via === "mcp" ? d.via : null,
              mcp_client: str(d.mcp_client) ? d.mcp_client : null,
            },
          }
        : null;
    case "worker_reply":
      return str(d.run_id) && str(d.text) && str(d.at) ? { kind: "worker_reply", reply: { run_id: d.run_id, text: d.text, at: d.at } } : null;
    default:
      return null;
  }
}

const primitive = (v: unknown): v is string | number | boolean =>
  typeof v === "string" || typeof v === "number" || typeof v === "boolean";

/**
 * A line's text in plain words (#260). The server falls back to an event's data as JSON when it
 * has no text of its own (`floor_stream.row_view`), and live that put
 * `{"attempt": 2, "parent_run_id": "run_9549…"}` in the feed. The two attempt events name the
 * run they link to by its bay number when the Floor knows it (`bayOf`), else by its id. Any other
 * flat JSON object reads as its fields ("sandbox name pf-run-08 · warm yes"). One with a nested
 * value (an agent's stream-json tool call, `line_view`'s fallback) or no fields is shown whole, as
 * is text that is not a JSON object: nothing an agent did may drop out of the feed. Still
 * untrusted: rendered as text only.
 */
export function eventWords(e: RunEventView, bayOf: (runId: string) => number | null): string {
  const data = e.text.trimStart().startsWith("{") ? parse(e.text) : null;
  if (!isObject(data)) return e.text;
  const bay = (id: string) => {
    const seq = bayOf(id);
    return seq === null ? id : bayLabel(seq);
  };
  const run = (id: string) => `run ${bay(id)}`;
  // Codex --json, which the server leaves as JSON: its own message, and a command it runs
  // (a finished command keeps its output and exit code: it is shown whole, below)
  const item = isObject(data.item) ? data.item : null;
  if (e.kind === "item.completed" && item?.type === "agent_message" && typeof item.text === "string" && item.text.trim()) return item.text;
  if (e.kind === "item.started" && item?.type === "command_execution" && typeof item.command === "string") return `$ ${item.command}`;
  const attempt = typeof data.attempt === "number" ? ` · attempt ${data.attempt}` : "";
  if (e.kind === "run_retried" && typeof data.parent_run_id === "string") return `Retry of ${run(data.parent_run_id)}${attempt}`;
  if (e.kind === "approvals_resumed" && typeof data.child_run_id === "string") return `Continued as ${run(data.child_run_id)}${attempt}`;
  const word = (v: string | number | boolean | null) => (v === null ? "none" : v === true ? "yes" : v === false ? "no" : String(v));
  const fields = Object.entries(data);
  const flat = fields.every(([, v]) => v === null || primitive(v) || (Array.isArray(v) && v.every(primitive)));
  if (!flat || fields.length === 0) return e.text;
  return fields
    .map(([key, v]) => {
      // "parent_run_id": "run_9549…" reads "parent run 01"
      if (typeof v === "string" && key.endsWith("run_id")) return `${key.slice(0, -3).replace(/_/g, " ")} ${bay(v)}`;
      const name = key.replace(/_/g, " ");
      return Array.isArray(v) ? `${name} ${v.map(word).join(", ")}` : `${name} ${word(v as string | number | boolean | null)}`;
    })
    .join(" · ");
}

/** Claude stream-json's assistant text and final result (the server picks their text out). */
const AGENT_KINDS: ReadonlySet<string> = new Set(["assistant", "result"]);

/**
 * "agent" for the agent's own words (#260): Claude's assistant text and final result, Codex's
 * agent_message. The feed gives them its full width in the reading face; everything else (ids,
 * commands, tool output, raw JSON) stays mono in its columns.
 */
export function feedVoice(e: RunEventView): "agent" | null {
  const json = e.text.trimStart().startsWith("{");
  if (AGENT_KINDS.has(e.kind)) return json ? null : "agent";
  if (!json) return null;
  const data = parse(e.text);
  const item = isObject(data) && isObject(data.item) ? data.item : null;
  return e.kind === "item.completed" && item?.type === "agent_message" && typeof item.text === "string" && item.text.trim() ? "agent" : null;
}
