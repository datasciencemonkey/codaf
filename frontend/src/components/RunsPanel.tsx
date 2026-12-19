import { useEffect, useId, useLayoutEffect, useMemo, useRef } from "react";
import { isAllowedOpenUrl } from "../a2ui/A2UISurface";
import { prefersReducedMotion } from "../motion/gsapMotion";
import { RunResults, parseRunResults } from "../runs/RunResults";

/**
 * Factories & Runs: self-explaining run cards (#101).
 *
 * Every string a run carries (title, summary, report, transcript) can originate from a GitHub
 * issue or an agent, so it is rendered strictly as React text nodes: no HTML, no Markdown.
 */

export interface RunCardData {
  run_id: string;
  factory_id: string;
  issue_number: number;
  attempt: number;
  target: string;
  state: string;
  title?: string | null;
  summary?: string | null;
  last_event_at?: string | null;
  pr_url?: string | null;
  report_json?: unknown;
  ssh_command?: string | null;
  /** #145: the run's results from /api/runs (validated by `parseRunResults`). */
  results?: unknown;
}

export interface RunTranscript {
  runId: string;
  /** Raw `run_event` SSE payloads, oldest first. */
  lines: string[];
  live: boolean;
  /** The run state reported by the stream's `event: end`, once it arrives. */
  endState?: string | null;
}

/** Bump `seq` to scroll a run card into view and focus it again (e.g. Inspect Stream). */
export interface RunFocusRequest {
  runId: string;
  seq: number;
}

export interface RunsPanelProps {
  runs: readonly RunCardData[];
  factories: readonly { factory_id: string; name: string }[];
  workspaceHost: string;
  transcript: RunTranscript | null;
  focusRequest?: RunFocusRequest | null;
  /** Appended to privileged action labels, e.g. " (Touch ID)". */
  actionSuffix?: string;
  /** Clock for relative times; defaults to the render time. */
  now?: number;
  onViewTranscript: (runId: string) => void;
  onHideTranscript: () => void;
  onCancelRun: (runId: string) => void;
  onRetryRun: (runId: string) => void;
  onOpenSsh: (sshCommand: string) => void;
}

const CANCELLABLE = new Set([
  "queued",
  "dispatched",
  "running",
  "publishing",
  "awaiting_input",
  "paused_auth",
]);
/** Runs that stopped and wait on a human: their summary says why, in plain text. */
const EXPLAINED = new Set(["failed", "needs_human"]);
const LANDED_STATES = new Set(["done", "in_review"]);
const NEUTRAL_STATES = new Set(["cancelled", "closed_unmerged"]);

/** The event display's encoding (design spec §3, §14): landed solid, stopped amber, a run waiting
 * on the owner dashed, runs in flight blue. */
function stateTone(state: string): string {
  if (LANDED_STATES.has(state)) return "codaf-pill is-landed";
  if (EXPLAINED.has(state) || state === "paused_auth") return "codaf-pill is-stopped";
  if (state === "awaiting_input") return "codaf-pill is-drafted";
  if (NEUTRAL_STATES.has(state)) return "codaf-pill";
  return "codaf-pill is-info";
}

/* ------------------------------------------------------------------ */
/* Pure helpers                                                         */
/* ------------------------------------------------------------------ */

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

/* ------------------------------------------------------------------ */
/* Transcript                                                           */
/* ------------------------------------------------------------------ */

/** Within this many px of the bottom counts as "following the tail". */
const FOLLOW_SLACK_PX = 24;

function transcriptStatus(t: RunTranscript): { label: string; tone: string } {
  if (t.live) return { label: "Live", tone: "is-connected" };
  if (t.endState) return { label: `Ended (${t.endState})`, tone: "is-ended" };
  return { label: "Disconnected", tone: "is-disconnected" };
}

function RunTranscriptView({ transcript, id }: { transcript: RunTranscript; id: string }) {
  const logRef = useRef<HTMLOListElement | null>(null);
  const followRef = useRef(true);
  const rows = useMemo(() => transcript.lines.map(formatTranscriptLine), [transcript.lines]);
  const status = transcriptStatus(transcript);

  // Keep the newest line in view while live, unless the reader scrolled up to look back
  useLayoutEffect(() => {
    const log = logRef.current;
    if (log && transcript.live && followRef.current) log.scrollTop = log.scrollHeight;
  }, [rows.length, transcript.live]);

  const onScroll = () => {
    const log = logRef.current;
    if (!log) return;
    followRef.current = log.scrollHeight - log.scrollTop - log.clientHeight <= FOLLOW_SLACK_PX;
  };

  return (
    <section
      className="codaf-console codaf-run-transcript"
      id={id}
      data-testid="run-sse-transcript"
      aria-label={`Transcript for ${transcript.runId}`}
    >
      <div className="codaf-console-bar">
        <strong className="codaf-run-transcript-title">Transcript · {transcript.runId}</strong>
        <span className={`codaf-console-status ${status.tone}`} role="status">
          {transcript.live && <span className="codaf-dot" aria-hidden="true" />}
          {status.label}
        </span>
      </div>
      {rows.length === 0 ? (
        <p className="codaf-run-transcript-empty">
          {transcript.live ? "Connecting to the run stream…" : "No events were recorded for this run."}
        </p>
      ) : (
        <ol
          className="codaf-run-transcript-log"
          ref={logRef}
          onScroll={onScroll}
          tabIndex={0}
          aria-label="Run events"
          data-testid="run-transcript-log"
        >
          {rows.map((row, i) =>
            row.type === null ? (
              <li key={i} className="codaf-run-transcript-row is-raw">
                {row.text}
              </li>
            ) : (
              <li key={i} className="codaf-run-transcript-row">
                {row.time && (
                  <>
                    <span className="codaf-run-transcript-time">{row.time}</span>
                    {" · "}
                  </>
                )}
                <span className="codaf-run-transcript-type">{row.type}</span>
                {row.text && (
                  <>
                    {" · "}
                    <span className="codaf-run-transcript-text">{row.text}</span>
                  </>
                )}
              </li>
            )
          )}
        </ol>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Panel                                                                */
/* ------------------------------------------------------------------ */

export function RunsPanel({
  runs,
  factories,
  workspaceHost,
  transcript,
  focusRequest,
  actionSuffix = "",
  now,
  onViewTranscript,
  onHideTranscript,
  onCancelRun,
  onRetryRun,
  onOpenSsh,
}: RunsPanelProps) {
  const idPrefix = useId();
  const cardRefs = useRef(new Map<string, HTMLElement>());
  const headingRefs = useRef(new Map<string, HTMLElement>());
  const handledSeq = useRef<number | null>(null);
  const clockNow = now ?? Date.now();

  const factoryNames = useMemo(
    () => new Map(factories.map((f) => [f.factory_id, f.name])),
    [factories]
  );
  const transcriptListed = transcript !== null && runs.some((r) => r.run_id === transcript.runId);
  const transcriptId = `${idPrefix}-transcript`;

  // Inspect Stream: land on the run card + its inline transcript instead of the page top. Runs
  // may load after the request, so it stays pending until the card exists.
  useEffect(() => {
    if (!focusRequest || handledSeq.current === focusRequest.seq) return;
    const target =
      cardRefs.current.get(focusRequest.runId) ??
      (transcript?.runId === focusRequest.runId ? document.getElementById(transcriptId) : null);
    if (!target) return;
    handledSeq.current = focusRequest.seq;
    if (typeof target.scrollIntoView === "function") {
      target.scrollIntoView({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "nearest",
      });
    }
    // preventScroll: the scroll above (possibly smooth) owns positioning
    (headingRefs.current.get(focusRequest.runId) ?? target).focus({ preventScroll: true });
  }, [focusRequest, runs, transcript?.runId, transcriptId]);

  if (runs.length === 0 && !transcript) return null;

  return (
    <div className="codaf-runs-panel" data-testid="runs-panel">
      {runs.length > 0 && <h3 className="codaf-group-title">Runs</h3>}

      {transcript && !transcriptListed && (
        <RunTranscriptView transcript={transcript} id={transcriptId} />
      )}

      {runs.map((r) => {
        const factory = factoryNames.get(r.factory_id) || r.factory_id;
        const heading = `${factory} #${r.issue_number}${r.title ? `: ${r.title}` : ""}`;
        const ago = formatRelativeTime(r.last_event_at, clockNow);
        const results = parseRunResults(r.results, r.run_id);
        // With results (#145) the results view owns the reason and the PR link
        const explained = !results && EXPLAINED.has(r.state) && Boolean(r.summary);
        const prUrl =
          !results &&
          r.state === "in_review" &&
          r.pr_url &&
          isAllowedOpenUrl(r.pr_url, workspaceHost)
            ? r.pr_url
            : null;
        const open = transcript?.runId === r.run_id;
        const headingId = `${idPrefix}-${r.run_id}-title`;

        return (
          <article
            key={r.run_id}
            ref={(el) => {
              if (el) cardRefs.current.set(r.run_id, el);
              else cardRefs.current.delete(r.run_id);
            }}
            className={open ? "codaf-item codaf-run-card is-active" : "codaf-item codaf-run-card"}
            data-testid={`run-${r.run_id}`}
            aria-labelledby={headingId}
          >
            <div className="codaf-item-row">
              <h4
                className="codaf-run-title"
                id={headingId}
                tabIndex={-1}
                ref={(el) => {
                  if (el) headingRefs.current.set(r.run_id, el);
                  else headingRefs.current.delete(r.run_id);
                }}
              >
                {heading}
              </h4>
              <span className={stateTone(r.state)} data-testid="run-state">
                {r.state.replace(/_/g, " ")}
              </span>
            </div>

            <div className="codaf-meta-strip">
              <span className="codaf-pill">{r.target}</span>
              <span className="codaf-pill codaf-tabular">attempt {r.attempt}</span>
              <span className="codaf-run-meta">
                <span className="codaf-mono">{r.run_id}</span>
                {ago && r.last_event_at && (
                  <>
                    {" · "}
                    <time dateTime={r.last_event_at} title={new Date(r.last_event_at).toLocaleString()}>
                      {ago}
                    </time>
                  </>
                )}
              </span>
            </div>

            {results && (
              <RunResults
                runId={r.run_id}
                state={r.state}
                target={r.target}
                results={results}
                prUrl={r.state === "in_review" || r.state === "done" ? r.pr_url : null}
                workspaceHost={workspaceHost}
              />
            )}

            {explained && (
              <div className="codaf-run-reason" data-testid={`run-summary-${r.run_id}`}>
                <span className="codaf-run-reason-label">
                  {r.state === "failed" ? "Why it failed" : "Why it needs you"}
                </span>
                <p className="codaf-run-reason-text">{r.summary}</p>
              </div>
            )}

            {r.report_json != null && (
              <details className="codaf-details codaf-run-report">
                <summary>Raw untrusted report</summary>
                <pre className="codaf-code-pre" data-testid={`run-report-${r.run_id}`}>
                  {JSON.stringify(r.report_json, null, 2)}
                </pre>
              </details>
            )}

            <div className="codaf-input-row">
              <button
                type="button"
                aria-expanded={open}
                aria-controls={open ? transcriptId : undefined}
                onClick={() => (open ? onHideTranscript() : onViewTranscript(r.run_id))}
              >
                {open ? "Hide transcript" : "View transcript"}
              </button>
              {prUrl && (
                <a className="codaf-btn-link" href={prUrl} target="_blank" rel="noopener noreferrer">
                  Open Pull Request ↗
                </a>
              )}
              {CANCELLABLE.has(r.state) && (
                <button type="button" onClick={() => onCancelRun(r.run_id)}>
                  Cancel Run{actionSuffix}
                </button>
              )}
              {EXPLAINED.has(r.state) && (
                <button type="button" className="btn-primary" onClick={() => onRetryRun(r.run_id)}>
                  Retry Run{actionSuffix}
                </button>
              )}
              {r.ssh_command && (
                <>
                  <button type="button" onClick={() => onOpenSsh(r.ssh_command!)}>
                    Open Sandbox SSH
                  </button>
                  <code>{r.ssh_command}</code>
                </>
              )}
            </div>

            {open && transcript && <RunTranscriptView transcript={transcript} id={transcriptId} />}
          </article>
        );
      })}
    </div>
  );
}
