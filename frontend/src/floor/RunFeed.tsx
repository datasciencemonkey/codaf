import { createContext, useContext, useLayoutEffect, useRef } from "react";
import type { RunEventView } from "../api/types";
import { AgentText } from "./ApprovalCard";
import { eventWords, feedVoice } from "./runEvents";
import { clockTime } from "./runsModel";
import type { RunEvents } from "./useRunEvents";
import "./runs.styles.css";

/**
 * A focused bay's activity (Floorplan spec §2.3 Sketch C, §6.6): time, kind and text, one line
 * per event, as plain text nodes (every line can come from an agent or a repo). It follows the
 * newest line while the reader is at the bottom and stops following when they scroll up to
 * look back. A guardrail line carries an amber edge and says what happened in words.
 */

const STATUS: Record<RunEvents["status"], string> = {
  connecting: "Connecting…",
  live: "Live",
  reconnecting: "Reconnecting…",
  ended: "Ended",
  failed: "Couldn't connect",
};

const GUARD_WORD: Record<NonNullable<RunEventView["guardrail"]>, string> = {
  hook_denied: "Command blocked",
  judge_blocked: "Content blocked",
  judge_flagged: "Flagged, not blocked",
};

/** A run's bay number from its id, for lines that name another run (the Floor provides it). */
export const RunBayLookup = createContext<(runId: string) => number | null>(() => null);

/** Within this many px of the bottom counts as following the tail. */
const FOLLOW_SLACK_PX = 24;

export function RunFeed({ events, status }: Pick<RunEvents, "events" | "status">) {
  const listRef = useRef<HTMLDivElement | null>(null);
  const following = useRef(true);
  const bayOf = useContext(RunBayLookup);

  // Keyed on the newest event, not the count: at the 500-line cap the count stops changing
  const newest = events.at(-1)?.key;
  useLayoutEffect(() => {
    const list = listRef.current;
    if (list && following.current) list.scrollTop = list.scrollHeight;
  }, [newest]);

  const onScroll = () => {
    const list = listRef.current;
    if (list) following.current = list.scrollHeight - list.scrollTop - list.clientHeight <= FOLLOW_SLACK_PX;
  };

  const empty =
    status === "connecting"
      ? "Connecting…"
      : status === "ended"
        ? "Nothing was recorded for this run."
        : status === "failed"
          ? "Couldn't connect to this run's activity."
          : "Nothing yet.";

  return (
    <section className="fp-feed">
      <div className="fp-feed-head">
        <span className="fp-label">Activity</span>
        <span className="fp-feed-status" data-status={status} role="status">
          {STATUS[status]}
        </span>
      </div>
      {events.length === 0 ? (
        <p className="fp-feed-empty">{empty}</p>
      ) : (
        <div className="fp-feed-list" ref={listRef} onScroll={onScroll} role="log" aria-label="Activity" tabIndex={0}>
          <ol className="fp-feed-rows">
            {events.map((e) => (
              <li key={e.key} className="fp-feed-row" data-guardrail={e.guardrail ?? undefined} data-chat={e.chat} data-voice={feedVoice(e) ?? undefined}>
                <time className="fp-feed-time" dateTime={e.at || undefined}>
                  {clockTime(e.at, true) ?? ""}
                </time>
                <span className="fp-feed-kind">{e.guardrail ? GUARD_WORD[e.guardrail] : e.kind}</span>
                <span className="fp-feed-text">
                  <AgentText text={eventWords(e, bayOf)} />
                </span>
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}
