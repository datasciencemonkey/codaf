import { useEffect, useState } from "react";
import { useApi } from "../api/context";
import type { RunEventView, RunState, UpdateSummary } from "../api/types";
import { latestMessage, latestReply } from "./chatModel";
import { CHAT_EVENTS, readChatFrame, readRunEnd, readRunEvent } from "./runEvents";
import type { ChatFrames } from "./WorkerBubble";

/**
 * A focused run's activity, live (Floorplan spec §3.3 `useRunEvents`, #209). It follows the
 * contract's run stream (`api.views.openRunStream`, #220) while `runId` is set and closes it when
 * the bay is unfocused. The run's end (`run_end`, also sent at once for a run that no longer
 * exists) closes the stream before the browser can reconnect. A dropped stream says
 * "Reconnecting…" and reopens with a backoff; the server replays from the start, and an event
 * already shown is skipped by its SSE id (`<event_id>` for a row, `f:<n>` for an events.jsonl
 * line), or by its payload where a stream has no ids. Five failures in a row with nothing
 * received stop the retries: "Couldn't connect".
 *
 * An open chat (#312) keeps the stream open past the run's end, and its frames ride it: a push
 * to the PR (`pr_updated`) and the chat's close (`chat_closed`) are lines in the feed; the
 * owner's message and the worker's reply (`worker_message`, `worker_reply`) go to the bubble,
 * and each push's summary to the summary card. `run_end` comes only after `chat_closed`.
 */
export type FeedStatus = "connecting" | "live" | "reconnecting" | "ended" | "failed";

/** An event with the key it keeps for as long as it is on screen; `chat` marks a chat frame's line. */
export type FeedEvent = RunEventView & { key: string; chat?: "pr_updated" | "chat_closed" };

export interface RunEvents {
  events: FeedEvent[];
  status: FeedStatus;
  /** The state the stream ended with; null until it ends (or when the run is gone). */
  endState: RunState | null;
  /** The chat's newest message and reply, and the pushes' summaries, since the stream opened. */
  chat: ChatFrames & { updates: UpdateSummary[] };
}

/** The newest events kept on screen: the feed is a tail, not an archive. */
const MAX_EVENTS = 500;
/** The waits before each reopen; one more failure after the last gives up. */
const RETRY_MS = [1_000, 2_000, 4_000, 8_000];

const EMPTY: RunEvents = { events: [], status: "connecting", endState: null, chat: { message: null, reply: null, updates: [] } };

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

    /** A chat frame (#312): a feed line for a push or the close, the rest for the bubble. */
    const chatFrame = (event: string, data: string, id: string) => {
      // A replay repeats a frame exactly; the payload is in the key too, since a frame sent
      // without an id inherits the one before it (the EventSource keeps the last id)
      const seenKey = `chat:${event}:${id}:${data}`;
      if (seen.has(seenKey)) return;
      seen.add(seenKey);
      const frame = readChatFrame(event, data);
      if (!frame) return;
      count += 1;
      const seq = count;
      const key = `c:${seq}`;
      update((f) => {
        const line = (e: Omit<FeedEvent, "key" | "seq" | "guardrail">): RunEvents => ({
          ...f,
          status: "live",
          events: [...f.events, { ...e, key, seq, guardrail: null }].slice(-MAX_EVENTS),
        });
        switch (frame.kind) {
          case "pr_updated": {
            const next = line({ at: frame.at, kind: "PR updated", text: `PR #${frame.pr}${frame.update?.done ? ` · ${frame.update.done}` : ""}`, chat: "pr_updated" });
            return frame.update ? { ...next, chat: { ...next.chat, updates: [frame.update, ...next.chat.updates] } } : next;
          }
          case "chat_closed":
            return line({ at: frame.at, kind: "Chat closed", text: frame.reason, chat: "chat_closed" });
          case "worker_message":
            return { ...f, chat: { ...f.chat, message: latestMessage(f.chat.message, frame.message) } };
          case "worker_reply":
            return { ...f, chat: { ...f.chat, reply: latestReply(f.chat.reply, frame.reply) } };
        }
      });
    };

    const end = (payload: string) => {
      done = true;
      es?.close();
      update((f) => ({ ...f, status: "ended", endState: readRunEnd(payload) }));
    };

    const open = () => {
      retry = null;
      const source = api.views.openRunStream(runId);
      if (!source) {
        // A browser without EventSource can't follow a live run
        done = true;
        update((f) => ({ ...f, status: "failed" }));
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
      for (const event of CHAT_EVENTS) {
        source.addEventListener(event, (ev) => {
          failures = 0;
          const msg = ev as MessageEvent;
          chatFrame(event, String(msg.data ?? ""), msg.lastEventId ?? "");
        });
      }
      source.addEventListener("run_end", (ev) => end(String((ev as MessageEvent).data ?? "")));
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
