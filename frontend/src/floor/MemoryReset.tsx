import { useEffect, useId, useRef, useState } from "react";
import { AgentText } from "./ApprovalCard";

/**
 * "Reset conversation memory" (#236, backend #220): the agent keeps a rolling summary of the
 * owner's one conversation, and this clears it. It asks first, in place, and says exactly what
 * goes: only that summary. Runs, their history and the messages in the agent panel stay, and the
 * agent still sees its latest few messages as they were. Focus starts on Cancel; Escape steps
 * back without closing the sheet, except while the reset is on its way.
 */
export function MemoryReset({
  busy,
  error,
  onReset,
  onDone,
  onCancel,
}: {
  busy: boolean;
  error: string | null;
  /** Stepped back: the last failure's words are not shown next time. */
  onCancel(): void;
  /** Resolves true once the memory is reset. */
  onReset(): Promise<boolean>;
  /** After a reset the question closes; focus goes where the sheet says what happened. */
  onDone(): void;
}) {
  const titleId = useId();
  const noteId = useId();
  const [asking, setAsking] = useState(false);
  const [reset, setReset] = useState(0);
  const opener = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (asking) cancel.current?.focus();
  }, [asking]);
  // After the render that closed the question: only on a new reset, not when the callback changes
  const done = useRef(onDone);
  done.current = onDone;
  useEffect(() => {
    if (reset > 0) done.current();
  }, [reset]);

  // While the reset is on its way the question stays: its answer lands here, and focus with it
  const stepBack = () => {
    if (busy) return;
    setAsking(false);
    onCancel();
    window.setTimeout(() => opener.current?.focus(), 0);
  };

  if (!asking) {
    return (
      <div className="fp-memory">
        <button ref={opener} type="button" className="fp-memory-open" onClick={() => setAsking(true)}>
          Reset conversation memory…
        </button>
      </div>
    );
  }
  return (
    <div
      className="fp-memory-confirm"
      role="group"
      aria-labelledby={titleId}
      aria-describedby={noteId}
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        // The sheet closes on Escape at the document; here it only steps back
        e.stopPropagation();
        stepBack();
      }}
    >
      <p className="fp-memory-ask" id={titleId}>
        Reset the agent's memory of your conversation?
      </p>
      <p className="fp-memory-note" id={noteId}>
        This clears only the agent's summary of older messages. Your runs and their history stay, and so do the
        messages in the agent panel. The agent still sees its latest few messages.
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
        {/* aria-disabled, not disabled: the focused button keeps focus while the reset is sent */}
        <button
          type="button"
          className="fp-memory-reset"
          aria-disabled={busy || undefined}
          aria-busy={busy || undefined}
          onClick={() => {
            if (busy) return;
            void onReset().then((done) => {
              if (!done) return;
              setAsking(false);
              setReset((n) => n + 1);
            });
          }}
        >
          {busy ? "Resetting…" : "Reset memory"}
        </button>
      </div>
    </div>
  );
}
