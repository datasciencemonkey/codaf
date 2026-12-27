import { forwardRef, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";

/**
 * The agent panel's composer (Floorplan spec §2.5, §6.3): one field, "Message to the agent".
 * Enter sends, Shift+Enter is a new line. While a turn is in flight, or while the agent is not
 * ready, Send waits (with the reason in words); typing never does.
 */
export interface AgentComposerProps {
  busy: boolean;
  /** Why the agent can't take a message yet, or null when it can. */
  notReadyReason: string | null;
  /** Resolves true once the message is on its way; false leaves it in the field. */
  onSend(text: string): Promise<boolean>;
  /** The owner typed: the pill opens into the dock. */
  onType?(): void;
  /**
   * Words to put in the field for the owner to read and send (a follow-up a reply offers);
   * a new `key` puts them in again. Never sent on its own.
   */
  prefill?: { text: string; key: number } | null;
  placeholder?: string;
}

/** The field grows with its text up to this many lines, then scrolls. */
const MAX_LINES = 6;
const LINE_PX = 24;

export const AgentComposer = forwardRef<HTMLTextAreaElement, AgentComposerProps>(function AgentComposer(
  { busy, notReadyReason, onSend, onType, prefill = null, placeholder = "Tell the agent what to validate…" },
  ref
) {
  const [draft, setDraft] = useState("");
  const local = useRef<HTMLTextAreaElement | null>(null);

  const prefillKey = prefill?.key;
  const prefillText = prefill?.text;
  useEffect(() => {
    if (prefillKey === undefined || prefillText === undefined) return;
    setDraft(prefillText);
    local.current?.focus();
  }, [prefillKey, prefillText]);
  const reasonId = useId();
  const canSend = !busy && notReadyReason === null && draft.trim() !== "";

  useLayoutEffect(() => {
    const el = local.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_LINES * LINE_PX + 16)}px`;
  }, [draft]);

  const send = async () => {
    if (!canSend) return;
    const text = draft;
    if (await onSend(text)) setDraft((now) => (now === text ? "" : now));
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    void send();
  };

  return (
    <form
      className="fp-composer"
      data-busy={busy || undefined}
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      <textarea
        ref={(el) => {
          local.current = el;
          if (typeof ref === "function") ref(el);
          else if (ref) ref.current = el;
        }}
        className="fp-composer-field"
        rows={1}
        aria-label="Message to the agent"
        aria-describedby={notReadyReason ? reasonId : undefined}
        placeholder={placeholder}
        value={draft}
        onChange={(e) => {
          setDraft(e.target.value);
          onType?.();
        }}
        onKeyDown={onKeyDown}
      />
      <button
        type="submit"
        className="fp-composer-send"
        aria-label={busy ? "Sending…" : "Send"}
        title={busy ? "Sending…" : "Send (Enter)"}
        disabled={!canSend}
      >
        <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
          <path d="M3 8h9M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
        </svg>
      </button>
      {notReadyReason && (
        <p className="fp-composer-reason" id={reasonId}>
          {notReadyReason}
        </p>
      )}
    </form>
  );
});
