import { forwardRef, useId, useRef } from "react";

/**
 * The first-run composer (Floorplan spec §2.9, S6 #224): Launch's request beam on the Floor. A
 * field runs from the column's edge into the detector, joined by a hairline to the round send
 * button at the core. The hairline turns ink while there is text; the button is the screen's one
 * Lava element only when the Next line carries no action (`primary`). Enter or the button sends;
 * the parent decides what sending means (`useFirstRun`).
 */
export interface StartComposerProps {
  text: string;
  onText(text: string): void;
  onSend(from: DOMRect | null): void;
  busy: boolean;
  /** The send is the single next action on screen: draw it Lava (when there is text). */
  primary: boolean;
  error: string | null;
  /** The agent can't take a message yet: the send waits, and says why. */
  notReadyReason?: string | null;
}

export const START_PLACEHOLDER = "validate org/repo: what to check";

function VertexArrow() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M4 12h15M13 5.5 19.5 12 13 18.5" />
    </svg>
  );
}

export const StartComposer = forwardRef<HTMLInputElement, StartComposerProps>(function StartComposer(
  { text, onText, onSend, busy, primary, error, notReadyReason = null },
  fieldRef
) {
  const formRef = useRef<HTMLFormElement>(null);
  const errorId = useId();
  const hasText = text.trim().length > 0;
  const blocked = notReadyReason !== null;
  const note = error ?? notReadyReason;
  return (
    <form
      ref={formRef}
      className="fp-beam"
      data-has-text={hasText || undefined}
      data-primary={(primary && hasText && !blocked) || undefined}
      aria-busy={busy || undefined}
      onSubmit={(e) => {
        e.preventDefault();
        if (!hasText || busy || blocked) return;
        onSend(formRef.current?.getBoundingClientRect() ?? null);
      }}
    >
      <label className="fp-beam-field">
        <span className="fp-visually-hidden">Message to the agent</span>
        <input
          ref={fieldRef}
          className="fp-beam-input"
          placeholder={START_PLACEHOLDER}
          value={text}
          readOnly={busy}
          autoComplete="off"
          spellCheck={false}
          aria-describedby={note ? errorId : undefined}
          onChange={(e) => onText(e.target.value)}
        />
      </label>
      <span className="fp-beam-wire" aria-hidden="true" />
      <button type="submit" className="fp-vertex" disabled={!hasText || busy || blocked} aria-label={busy ? "Sending…" : "Send"}>
        <VertexArrow />
      </button>
      {error ? (
        <p className="fp-beam-error" id={errorId} role="alert">
          {error}
        </p>
      ) : (
        notReadyReason && (
          <p className="fp-beam-error fp-beam-wait" id={errorId}>
            {notReadyReason}
          </p>
        )
      )}
    </form>
  );
});
