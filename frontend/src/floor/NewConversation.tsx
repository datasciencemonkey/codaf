import { useEffect, useId, useRef, useState } from "react";
import { AgentText } from "./ApprovalCard";
import "./conversation.styles.css";

/**
 * New conversation (#303), asked in place: the agent starts fresh (it no longer sees this
 * conversation or its summary), this conversation is kept read-only under Earlier conversations,
 * and runs and what the agent has learned stay. It replaces "Reset conversation memory", which it
 * covers. Focus starts on Cancel; Escape steps back without closing what it sits in, except while
 * the start is on its way. A 409 (the agent still replying) comes back as `error`, in plain words.
 */
export function NewConversationAsk({
  busy,
  error,
  onStart,
  onCancel,
}: {
  busy: boolean;
  error: string | null;
  onStart(): void;
  onCancel(): void;
}) {
  const titleId = useId();
  const noteId = useId();
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => cancel.current?.focus(), []);
  const stepBack = () => {
    if (!busy) onCancel();
  };
  return (
    <div
      className="fp-memory-confirm"
      role="group"
      aria-labelledby={titleId}
      aria-describedby={noteId}
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        // The sheet or panel closes on Escape at the document; here it only steps back
        e.stopPropagation();
        stepBack();
      }}
    >
      <p className="fp-memory-ask" id={titleId}>
        Start a new conversation?
      </p>
      <p className="fp-memory-note" id={noteId}>
        The agent starts fresh and won't see this conversation. It stays under Earlier conversations in Agent
        settings, read-only. Your runs and what the agent has learned stay.
      </p>
      {error && (
        <p className="fp-sheet-error" role="alert">
          <AgentText text={error} />
        </p>
      )}
      <div className="fp-memory-actions">
        <button ref={cancel} type="button" className="fp-text-btn" aria-disabled={busy || undefined} onClick={stepBack}>
          Cancel
        </button>
        {/* aria-disabled, not disabled: the focused button keeps focus while the start is sent */}
        <button
          type="button"
          className="fp-new-conv-start"
          aria-disabled={busy || undefined}
          aria-busy={busy || undefined}
          onClick={() => {
            if (!busy) onStart();
          }}
        >
          {busy ? "Starting…" : "Start new conversation"}
        </button>
      </div>
    </div>
  );
}

/** The Agent sheet's opener and question (the panel opens the same question from its menu). */
export function NewConversation({
  busy,
  error,
  onStart,
  onDone,
  onCancel,
}: {
  busy: boolean;
  error: string | null;
  /** Resolves true once the new conversation is current. */
  onStart(): Promise<boolean>;
  /** After a start the question closes; focus goes where the sheet says what happened. */
  onDone(): void;
  /** Stepped back: the last failure's words are not shown next time. */
  onCancel(): void;
}) {
  const [asking, setAsking] = useState(false);
  const [started, setStarted] = useState(0);
  const opener = useRef<HTMLButtonElement>(null);
  // After the render that closed the question: only on a new start, not when the callback changes
  const done = useRef(onDone);
  done.current = onDone;
  useEffect(() => {
    if (started > 0) done.current();
  }, [started]);

  if (!asking) {
    return (
      <div className="fp-memory">
        <button ref={opener} type="button" className="fp-memory-open" onClick={() => setAsking(true)}>
          New conversation…
        </button>
      </div>
    );
  }
  return (
    <NewConversationAsk
      busy={busy}
      error={error}
      onCancel={() => {
        setAsking(false);
        onCancel();
        window.setTimeout(() => opener.current?.focus(), 0);
      }}
      onStart={() =>
        void onStart().then((ok) => {
          if (!ok) return;
          setAsking(false);
          setStarted((n) => n + 1);
        })
      }
    />
  );
}
