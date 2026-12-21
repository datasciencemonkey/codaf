/**
 * The run's plain-text helpers (Floorplan spec §3.2: moved out of the old `RunsPanel` in S9):
 * relative times, one line of a run's activity, and a buffered run stream.
 *
 * Every string a run carries can originate from a GitHub issue or an agent, so callers render
 * these strictly as React text nodes: no HTML, no Markdown.
 */

/** "just now", "5m ago", "3h ago", "2d ago"; `null` for a missing or unparseable timestamp. */
export function formatRelativeTime(iso: string | null | undefined, now: number): string | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return null;
  const seconds = Math.max(0, Math.floor((now - at) / 1000));
  if (seconds < 45) return "just now";
  if (seconds < 3600) return `${Math.max(1, Math.floor(seconds / 60))}m ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86_400)}d ago`;
}

export interface TranscriptRow {
  /** Local HH:MM:SS, when the event carries a timestamp. */
  time: string | null;
  /** Event type; `null` marks a raw line shown exactly as received. */
  type: string | null;
  text: string;
}

const TIME_KEYS = ["at", "ts", "timestamp", "time"] as const;
const TEXT_KEYS = ["text", "message", "result", "summary", "question", "reason", "detail", "error"];
/** Envelope fields that never count as "leftover" content. */
const META_KEYS = new Set<string>(["type", "event_id", "source", "data", ...TIME_KEYS]);

type JsonObject = Record<string, unknown>;

function isObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function clock(value: unknown): string | null {
  if (typeof value !== "string" && typeof value !== "number") return null;
  // Bare numbers below 1e12 are epoch seconds, larger ones epoch milliseconds
  const date = new Date(typeof value === "number" && value < 1e12 ? value * 1000 : value);
  if (Number.isNaN(date.getTime())) return null;
  return [date.getHours(), date.getMinutes(), date.getSeconds()]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}

function pickText(obj: JsonObject): string | null {
  for (const key of TEXT_KEYS) {
    const value = obj[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  // Claude stream-json: {"type":"assistant","message":{"content":[{"type":"text","text":…}]}}
  const message = obj.message;
  if (isObject(message) && Array.isArray(message.content)) {
    const parts = message.content
      .map((part) => (isObject(part) && typeof part.text === "string" ? part.text.trim() : ""))
      .filter(Boolean);
    if (parts.length) return parts.join(" ");
  }
  if (typeof obj.command === "string" && obj.command.trim()) return `$ ${obj.command.trim()}`;
  return null;
}

/** One SSE payload as `HH:MM:SS · type · text`, or the raw line for anything unrecognised. */
export function formatTranscriptLine(raw: string): TranscriptRow {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { time: null, type: null, text: raw };
  }
  if (!isObject(parsed) || typeof parsed.type !== "string" || !parsed.type.trim()) {
    return { time: null, type: null, text: raw };
  }

  const time = TIME_KEYS.map((key) => clock(parsed[key])).find((t) => t !== null) ?? null;
  const type = parsed.type.trim();

  // codaf.events rows wrap their payload in `data`
  if (isObject(parsed.data)) {
    const data = parsed.data;
    const text = pickText(data) ?? (Object.keys(data).length ? JSON.stringify(data) : "");
    return { time, type, text };
  }

  let text = pickText(parsed);
  if (text === null && parsed.value !== undefined) text = JSON.stringify(parsed.value);
  if (text === null) {
    const rest = Object.fromEntries(Object.entries(parsed).filter(([k]) => !META_KEYS.has(k)));
    text = Object.keys(rest).length ? JSON.stringify(rest) : "";
  }
  return { time, type, text };
}

/** The run state from an `event: end` payload (`{"run_id":…,"state":…}`), if readable. */
export function readEndState(payload: string): string | null {
  try {
    const end: unknown = JSON.parse(payload);
    return isObject(end) && typeof end.state === "string" && end.state ? end.state : null;
  } catch {
    // A malformed end frame still ends the stream; the state just stays unknown
    return null;
  }
}

/** A fully buffered `text/event-stream` body as run_event payloads plus the `end` state. */
export function parseSseTranscript(body: string): { lines: string[]; endState: string | null } {
  const lines: string[] = [];
  let endState: string | null = null;
  for (const block of body.split(/\r?\n\r?\n/)) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split(/\r?\n/)) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
    }
    if (!data.length) continue;
    const payload = data.join("\n");
    if (event === "run_event") lines.push(payload);
    else if (event === "end") endState = readEndState(payload);
  }
  return { lines, endState };
}
