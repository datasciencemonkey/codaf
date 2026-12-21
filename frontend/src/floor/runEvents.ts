import type { RunEventView } from "../api/types";
import { formatTranscriptLine } from "../components/RunsPanel";

/**
 * One `run_event` payload as a `RunEventView` (Floorplan S1, #209). A frame already in the
 * contract's shape (`shared/events.schema.json`) passes through; today's `codaf.events` rows
 * (`{event_id, at, source, type, data}`) and `events.jsonl` lines are read with the
 * workstation's transcript reader, so the two screens say the same thing. `position` stands in
 * for `seq` when a line has no id. Every string stays a string: the feed renders text nodes only.
 */

const GUARDRAILS = new Set(["hook_denied", "judge_blocked", "judge_flagged"]);
const TIME_KEYS = ["at", "ts", "timestamp", "time"] as const;

type Json = Record<string, unknown>;
const isObject = (v: unknown): v is Json => typeof v === "object" && v !== null && !Array.isArray(v);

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
  let parsed: unknown = null;
  try {
    parsed = JSON.parse(payload);
  } catch {
    // Not JSON: shown exactly as received, below
  }
  if (isObject(parsed) && isFrame(parsed)) {
    return {
      seq: parsed.seq as number,
      at: parsed.at as string,
      kind: parsed.kind as string,
      text: parsed.text as string,
      guardrail: (parsed.guardrail ?? null) as RunEventView["guardrail"],
    };
  }
  const row = formatTranscriptLine(payload);
  const obj = isObject(parsed) ? parsed : {};
  const at = TIME_KEYS.map((k) => obj[k]).find((v): v is string => typeof v === "string") ?? "";
  return {
    seq: typeof obj.event_id === "number" ? obj.event_id : position,
    at,
    kind: row.type ?? "line",
    text: row.text,
    guardrail: null,
  };
}
