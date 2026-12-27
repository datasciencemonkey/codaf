import { useEffect, useId, useRef, useState } from "react";
import type { RunView } from "../api/types";
import { chatLink } from "./chatModel";
import { chatLive } from "./runState";
import { OutLink, OutputLinks, PrState, safeUrl } from "./RunLinks";
import { bayLabel, clockTime } from "./runsModel";
import "./chat.styles.css";

/**
 * An open worker chat on the Floor (#316; design 2026-12-22 "UI"). After its first task the run's
 * worker stays up until the owner closes the run: its row says "Shipped · chat open" (or "No
 * changes · chat open"), links the live chat ("Chat in Omni ↗"), its pull requests, when the app
 * last pushed the chat's changes ("PR updated 14:02") and why a push waits; Close ends it, and
 * asks first while the worker is mid-reply. Every word is the run view's (`RunView.chat`).
 */

/** "Chat in Omni ↗" while it is open, "Open in Omni ↗" once closed: only a real, allowed URL. */
export function ChatLink({ run, allowedHosts }: { run: RunView; allowedHosts: readonly string[] }) {
  const link = chatLink(run, allowedHosts);
  if (!link) return null;
  return (
    <span className="fp-run-link-slot" data-link={chatLive(run) ? "chat" : "transcript"}>
      <OutLink href={link.href}>{link.label}</OutLink>
    </span>
  );
}

/** PRs opened after `pr` merged while the chat was open (#316), oldest first. */
function FollowUps({ run, allowedHosts }: { run: RunView; allowedHosts: readonly string[] }) {
  const prs = run.chat?.follow_up_prs ?? [];
  return (
    <>
      {prs.map((pr) => {
        const href = safeUrl(pr.url, allowedHosts);
        const label = `Follow-up PR #${pr.number}`;
        return (
          <span key={pr.number} className="fp-chat-followup">
            {href ? <OutLink href={href}>{label}</OutLink> : <span>{label}</span>}
            <PrState pr={pr} />
          </span>
        );
      })}
    </>
  );
}

/** "PR updated 14:02": when the app last pushed the chat's changes to the PR. */
function Pushed({ run }: { run: RunView }) {
  const at = clockTime(run.chat?.last_push_at);
  return at ? (
    <span className="fp-chat-pushed">
      {"PR updated "}
      <time dateTime={run.chat?.last_push_at ?? undefined}>{at}</time>
    </span>
  ) : null;
}

/** Why the newest changes are not on the PR, in the backend's words: shape and word, never colour alone. */
export function HeldPush({ run }: { run: RunView }) {
  const why = run.chat?.push_held_reason;
  if (!why) return null;
  return (
    <span className="fp-chat-held">
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
        <path d="M8 2.5 14 13H2Z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
        <path d="M8 6.5v3M8 11v.5" stroke="currentColor" strokeWidth="1.5" />
      </svg>
      {`Not on the PR yet: ${why}`}
    </span>
  );
}

/** An open or closed chat's row links: the chat, the run's output, follow-ups, the last push, a held push. */
export function ChatLinks({ run, allowedHosts }: { run: RunView; allowedHosts: readonly string[] }) {
  if (!chatLive(run)) return <ChatLink run={run} allowedHosts={allowedHosts} />;
  return (
    <span className="fp-chat-links">
      <ChatLink run={run} allowedHosts={allowedHosts} />
      <OutputLinks run={run} allowedHosts={allowedHosts} />
      <FollowUps run={run} allowedHosts={allowedHosts} />
      <Pushed run={run} />
      <HeldPush run={run} />
    </span>
  );
}

/** Resolves null once the app took the close, else why not in plain words. */
export type CloseChatHandler = (run: RunView, stopTurn: boolean) => Promise<string | null>;

const MID_REPLY = "The worker is mid-reply. Closing stops that reply, and only what its last finished reply left goes to the PR.";

/**
 * Close (#316): ends the run's open chat. While the worker is mid-reply it asks first. A refusal
 * (today's backend answers every close 409) is said beside it in the backend's words, and Close
 * stays, so the owner is never left at a dead end: the chat link is still there too.
 */
export function CloseChat({ run, onClose, busy = false }: { run: RunView; onClose?: CloseChatHandler; busy?: boolean }) {
  const [asking, setAsking] = useState(false);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const why = useId();
  const keep = useRef<HTMLButtonElement | null>(null);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  useEffect(() => {
    if (asking) keep.current?.focus();
  }, [asking]);
  const chat = run.chat;
  if (!chat || chat.state !== "open" || !onClose) return null;
  const n = bayLabel(run.seq);

  const close = async (stopTurn: boolean) => {
    setAsking(false);
    setPending(true);
    setProblem(null);
    const reason = await onClose(run, stopTurn);
    if (!live.current) return;
    setPending(false);
    setProblem(reason);
  };

  if (!chat.can_close) {
    return (
      <span className="fp-chat-close">
        <span className="fp-chat-why" id={why}>
          {chat.close_blocked_reason ?? "The chat can't be closed right now."}
        </span>
        <button type="button" className="fp-run-action" aria-label={`Close run ${n}'s chat`} aria-describedby={why} disabled>
          Close
        </button>
      </span>
    );
  }
  if (asking) {
    return (
      <span
        className="fp-chat-close fp-chat-confirm"
        role="group"
        aria-label={`Close run ${n}'s chat?`}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.stopPropagation();
            setAsking(false);
          }
        }}
      >
        <span className="fp-chat-why">{MID_REPLY}</span>
        <button type="button" className="fp-run-action" ref={keep} onClick={() => setAsking(false)}>
          Keep chatting
        </button>
        <button type="button" className="fp-run-action" data-confirm="" onClick={() => void close(true)}>
          Stop and close
        </button>
      </span>
    );
  }
  return (
    <span className="fp-chat-close">
      {problem && (
        <span className="fp-chat-why" id={why} role="status">
          {problem}
        </span>
      )}
      <button
        type="button"
        className="fp-run-action"
        aria-label={`Close run ${n}'s chat`}
        aria-describedby={problem ? why : undefined}
        disabled={busy || pending}
        onClick={() => (chat.worker_busy ? setAsking(true) : void close(false))}
      >
        {pending ? "Closing…" : "Close"}
      </button>
    </span>
  );
}

/**
 * The chat in the focused bay (#316): where it stands in words, the follow-up PRs, the last push,
 * a held push, and why it closed (the backend's words).
 */
export function ChatFacts({ run, allowedHosts }: { run: RunView; allowedHosts: readonly string[] }) {
  const chat = run.chat;
  if (!chat || chat.state === "none") return null;
  const words =
    chat.state === "closed"
      ? `Closed${chat.closed_reason ? `: ${chat.closed_reason}` : "."}`
      : chat.state === "closing"
        ? "Closing: the last changes go to the PR, then the worker stops."
        : chat.worker_busy === true
          ? "Open. The worker is replying."
          : chat.worker_busy === false
            ? "Open. The worker waits for your next message."
            : "Open.";
  return (
    <div className="fp-detail-block">
      <span className="fp-label">Chat</span>
      <p className="fp-detail-text fp-chat-facts-line">
        <span>{words}</span>
        <FollowUps run={run} allowedHosts={allowedHosts} />
        <Pushed run={run} />
        <HeldPush run={run} />
      </p>
    </div>
  );
}
