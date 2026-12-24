import { useEffect, useId, useRef, useState, type KeyboardEvent, type Ref } from "react";
import type { RunView, WorkerMessageView, WorkerReplyView } from "../api/types";
import { AgentText } from "./AgentText";
import { bubbleOf, latestMessage, latestReply } from "./chatModel";
import { OutLink, safeUrl } from "./RunLinks";
import { bayLabel, clockTime } from "./runsModel";
import { ViaBadge } from "./ViaBadge";
import "./chat.styles.css";

/**
 * "Message the worker" (#317; design 2026-12-22 goal 6): a small bubble next to the worker, on a
 * working run and on an open chat. One field and Send: the app posts the text to that run's own
 * Omni session as the owner (`POST /api/runs/{id}/messages`). Under it, the owner's newest message
 * and how far it got (sent, delivered, or why it failed; "via MCP" when an MCP client sent it,
 * #346), and the worker's latest reply, clipped, with "More in Omni ↗" (the whole conversation
 * stays there). Disabled, with the backend's reason, while the worker can't take a message.
 * Enter sends, Shift+Enter is a new line.
 */

export type MessageOutcome = { ok: true; message: WorkerMessageView } | { ok: false; reason: string };
export type MessageHandler = (run: RunView, text: string) => Promise<MessageOutcome>;

/** What the run stream said since the bay opened (`worker_message`, `worker_reply` frames). */
export interface ChatFrames {
  message: WorkerMessageView | null;
  reply: WorkerReplyView | null;
}

/** As `WorkerMessageRequest.text`. */
const MAX_CHARS = 8000;

function MessageMark({ state }: { state: WorkerMessageView["state"] }) {
  return (
    <svg className="fp-bubble-mark" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
      {state === "sent" ? (
        <circle cx="6" cy="6" r="4" />
      ) : state === "delivered" ? (
        <path d="M2.5 6.5 5 9l4.5-6" />
      ) : (
        <path d="M3 3l6 6M9 3 3 9" />
      )}
    </svg>
  );
}

function stateWords(m: WorkerMessageView, waiting: boolean): string {
  const at = clockTime(m.sent_at);
  switch (m.state) {
    case "sent":
      return `Sent${at ? ` ${at}` : ""}${waiting ? " · it waits for the worker's reply to finish" : ""}`;
    case "delivered":
      return `Delivered${at ? ` · sent ${at}` : ""}`;
    default:
      return `Not delivered${m.reason ? `: ${m.reason}` : ""}`;
  }
}

export function WorkerBubble({
  run,
  allowedHosts,
  onSend,
  frames,
  id,
  fieldRef,
}: {
  run: RunView;
  allowedHosts: readonly string[];
  onSend?: MessageHandler;
  frames?: ChatFrames;
  id?: string;
  fieldRef?: Ref<HTMLTextAreaElement>;
}) {
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState<WorkerMessageView | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const reasonId = useId();
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const bubble = bubbleOf(run);
  if (!bubble) return null;
  const chat = run.chat;
  const disabled = bubble.disabled ?? (onSend ? null : "The worker can't take messages here.");
  const latest = latestMessage(chat?.latest_message, sent, frames?.message);
  const reply = latestReply(chat?.latest_reply, frames?.reply);
  const session = run.omni_session;
  const more = session && session.state !== "starting" ? safeUrl(session.url, allowedHosts) : null;
  const n = bayLabel(run.seq);
  const canSend = disabled === null && !sending && draft.trim() !== "" && draft.length <= MAX_CHARS;

  const send = async () => {
    if (!canSend || !onSend) return;
    const text = draft;
    setSending(true);
    setProblem(null);
    const out = await onSend(run, text);
    if (!live.current) return;
    setSending(false);
    if (out.ok) {
      setSent(out.message);
      setDraft((now) => (now === text ? "" : now));
    } else setProblem(out.reason);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Escape never throws a draft away: with text in the field it closes neither the bubble
    // nor the bay; empty, it goes on to whatever it closes
    if (e.key === "Escape" && draft !== "") {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    void send();
  };

  return (
    <div className="fp-bubble" id={id} role="group" aria-label={`Message the worker, run ${n}`}>
      <form
        className="fp-bubble-form"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <textarea
          ref={fieldRef}
          className="fp-bubble-field"
          rows={2}
          maxLength={MAX_CHARS}
          aria-label="Message the worker"
          aria-describedby={disabled ? reasonId : undefined}
          placeholder={disabled ? "" : "Feedback or more for the worker…"}
          disabled={disabled !== null}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <button type="submit" className="fp-bubble-send" disabled={!canSend} aria-label={sending ? "Sending…" : `Send to the worker of run ${n}`}>
          {sending ? "Sending…" : "Send"}
        </button>
      </form>
      {disabled && (
        <p className="fp-bubble-note" id={reasonId}>
          {disabled}
        </p>
      )}
      {problem && (
        <p className="fp-bubble-note" data-tone="err" role="status">
          {`Not sent: ${problem}`}
        </p>
      )}
      {latest && (
        <div className="fp-bubble-sent" data-state={latest.state}>
          {/* An MCP client wrote it on the owner's behalf (#346): behind the quotation rule, as
              the worker's reply is, with any hidden character shown */}
          <p className={latest.via === "mcp" ? "fp-bubble-text fp-bubble-clip" : "fp-bubble-text"}>
            <span className="fp-bubble-who">You</span>
            {latest.via === "mcp" ? <AgentText text={latest.text} /> : latest.text}
          </p>
          <p className="fp-bubble-state" role="status">
            <MessageMark state={latest.state} />
            {stateWords(latest, latest.state === "sent" && chat?.worker_busy === true)}
          </p>
          {latest.via === "mcp" && (
            <p className="fp-bubble-foot">
              <span className="fp-detail-tag">Agent-written text</span>
              <ViaBadge via={latest.via} mcp_client={latest.mcp_client} />
            </p>
          )}
        </div>
      )}
      {reply && (
        <div className="fp-bubble-reply">
          <p className="fp-bubble-text fp-bubble-clip">
            <span className="fp-bubble-who">Worker</span>
            <AgentText text={reply.text} />
          </p>
          <p className="fp-bubble-foot">
            <span className="fp-detail-tag">Agent-written text</span>
            {clockTime(reply.at) && <time dateTime={reply.at}>{clockTime(reply.at)}</time>}
            {more && <OutLink href={more}>More in Omni</OutLink>}
          </p>
        </div>
      )}
    </div>
  );
}

/** The row's way in: opens the bubble under the row and puts the cursor in its field. */
export function BubbleToggle({ run, open, controls, onToggle }: { run: RunView; open: boolean; controls: string; onToggle(): void }) {
  return (
    <button
      type="button"
      className="fp-run-action fp-bubble-toggle"
      aria-expanded={open}
      aria-controls={open ? controls : undefined}
      aria-label={`Message the worker: run ${bayLabel(run.seq)}`}
      onClick={onToggle}
    >
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
        <path d="M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2Z" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinejoin="round" />
      </svg>
      {/* Its name says the rest ("Message the worker: run 46"); a row's second line stays one line */}
      Message
    </button>
  );
}
