import { useEffect, useState } from "react";
import { useApi } from "../api/context";
import type { RunEventView, RunState } from "../api/types";
import { parseSseTranscript, readEndState } from "../components/RunsPanel";
import { readRunEvent } from "./runEvents";

/**
 * A focused run's activity, live (Floorplan spec §3.3 `useRunEvents`, #209). It follows the
 * run's stream through `api.runs.openStream` while `runId` is set and closes it when the bay is
 * unfocused. The run's end (`event: end`, or the contract's `run_end` frame) closes the stream
 * before the browser can reconnect. A dropped stream says "Reconnecting…" and reopens with a
 * backoff; the server replays from the start, and a payload already shown is skipped.
 */
export type FeedStatus = "connecting" | "live" | "reconnecting" | "ended";

export interface RunEvents {
  events: RunEventView[];
  status: FeedStatus;
  /** The state the stream ended with; null until it ends (or when the run is gone). */
  endState: RunState | null;
}

/** The newest events kept on screen: the feed is a tail, not an archive. */
const MAX_EVENTS = 500;
const RETRY_MS = [1_000, 2_000, 4_000, 8_000, 15_000];

const EMPTY: RunEvents = { events: [], status: "connecting", endState: null };

const RUN_STATES: ReadonlySet<string> = new Set<RunState>([
  "queued", "dispatched", "running", "publishing", "awaiting_input", "needs_human", "paused_auth",
  "in_review", "done", "failed", "cancelled", "closed_unmerged",
]);

/** The end frame's state, or null for one this build does not know ("missing": the run is gone). */
const endStateOf = (state: string | null): RunState | null =>
  state !== null && RUN_STATES.has(state) ? (state as RunState) : null;

export function useRunEvents(runId: string | null): RunEvents {
  const api = useApi();
  const [state, setState] = useState<{ runId: string | null; feed: RunEvents }>({ runId, feed: EMPTY });

  useEffect(() => {
    if (!runId) return;
    setState({ runId, feed: EMPTY });
    const seen = new Set<string>();
    let es: EventSource | null = null;
    let retry: number | null = null;
    let failures = 0;
    let done = false;
    const update = (fn: (feed: RunEvents) => RunEvents) =>
      setState((prev) => (prev.runId === runId ? { runId, feed: fn(prev.feed) } : prev));

    const add = (payloads: string[]) => {
      const fresh = payloads.filter((p) => !seen.has(p));
      if (!fresh.length) return update((f) => (f.status === "live" ? f : { ...f, status: "live" }));
      fresh.forEach((p) => seen.add(p));
      update((f) => ({
        ...f,
        status: "live",
        events: [...f.events, ...fresh.map((p, i) => readRunEvent(p, f.events.length + i + 1))].slice(-MAX_EVENTS),
      }));
    };

    const end = (payload: string) => {
      done = true;
      es?.close();
      update((f) => ({ ...f, status: "ended", endState: endStateOf(readEndState(payload)) }));
    };

    const open = () => {
      retry = null;
      const source = api.runs.openStream(runId);
      if (!source) {
        // No EventSource here: read the stream once as text
        void api.runs.readTranscript(runId).then((reply) => {
          if (done || !reply.ok) return;
          const { lines, endState } = parseSseTranscript(reply.data ?? "");
          add(lines);
          done = true;
          update((f) => ({ ...f, status: "ended", endState: endStateOf(endState) }));
        });
        return;
      }
      es = source;
      source.onopen = () => {
        failures = 0;
        update((f) => (f.status === "live" ? f : { ...f, status: "live" }));
      };
      source.addEventListener("run_event", (ev) => {
        failures = 0;
        add([String((ev as MessageEvent).data ?? "")]);
      });
      for (const type of ["end", "run_end"]) {
        source.addEventListener(type, (ev) => end(String((ev as MessageEvent).data ?? "")));
      }
      source.onerror = () => {
        source.close();
        if (done) return;
        update((f) => ({ ...f, status: "reconnecting" }));
        retry = window.setTimeout(open, RETRY_MS[Math.min(failures, RETRY_MS.length - 1)]);
        failures += 1;
      };
    };

    open();
    return () => {
      done = true;
      es?.close();
      if (retry !== null) window.clearTimeout(retry);
    };
  }, [api, runId]);

  return state.runId === runId ? state.feed : EMPTY;
}
