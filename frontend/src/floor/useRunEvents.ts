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
 * backoff; the server replays from the start, and an event already shown is skipped by its SSE
 * id (`<event_id>` for a row, `f:<n>` for an events.jsonl line), or by its payload where a
 * stream has no ids. Five failures in a row with nothing received (a 404 or a 401 looks the
 * same to an EventSource) stop the retries: "Couldn't connect".
 */
export type FeedStatus = "connecting" | "live" | "reconnecting" | "ended" | "failed";

/** An event with the key it keeps for as long as it is on screen. */
export type FeedEvent = RunEventView & { key: string };

export interface RunEvents {
  events: FeedEvent[];
  status: FeedStatus;
  /** The state the stream ended with; null until it ends (or when the run is gone). */
  endState: RunState | null;
}

/** The newest events kept on screen: the feed is a tail, not an archive. */
const MAX_EVENTS = 500;
/** The waits before each reopen; one more failure after the last gives up. */
const RETRY_MS = [1_000, 2_000, 4_000, 8_000];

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

    let count = 0;
    /** Payloads with their SSE ids ("" when the stream sends none). */
    const add = (frames: { data: string; id: string }[]) => {
      const fresh: FeedEvent[] = [];
      for (const { data, id } of frames) {
        const seenKey = id ? `id:${id}` : `raw:${data}`;
        if (seen.has(seenKey)) continue;
        seen.add(seenKey);
        count += 1;
        fresh.push({ ...readRunEvent(data, count), key: id ? `id:${id}` : `n:${count}` });
      }
      update((f) => ({
        ...f,
        status: "live",
        events: fresh.length ? [...f.events, ...fresh].slice(-MAX_EVENTS) : f.events,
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
          add(lines.map((data) => ({ data, id: "" })));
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
        const msg = ev as MessageEvent;
        add([{ data: String(msg.data ?? ""), id: msg.lastEventId ?? "" }]);
      });
      for (const type of ["end", "run_end"]) {
        source.addEventListener(type, (ev) => end(String((ev as MessageEvent).data ?? "")));
      }
      source.onerror = () => {
        source.close();
        if (done) return;
        failures += 1;
        if (failures > RETRY_MS.length) {
          done = true;
          update((f) => ({ ...f, status: "failed" }));
          return;
        }
        update((f) => ({ ...f, status: "reconnecting" }));
        retry = window.setTimeout(open, RETRY_MS[failures - 1]);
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
