import { useEffect, useState, type ReactNode } from "react";

/**
 * A remove control that asks once (Floorplan S5, #223): the first press arms it ("Confirm
 * remove"), the next one confirms. Escape or moving focus away steps back. It works the same
 * for a pointer, the keyboard and assistive tech; a live region says what the next press does.
 */
export function ConfirmButton({
  label,
  children,
  confirmLabel = "Confirm remove",
  note,
  describedBy,
  onConfirm,
  disabled = false,
  busy = false,
}: {
  /** The accessible name at rest ("Remove acme-style"). */
  label: string;
  /** What the button shows at rest (an icon or a word). */
  children: ReactNode;
  confirmLabel?: string;
  /** What confirming does, said while armed ("Later runs won't have it."). */
  note?: string;
  /** The id of what it removes, when the label alone doesn't say. */
  describedBy?: string;
  onConfirm(): void;
  disabled?: boolean;
  busy?: boolean;
}) {
  const [armed, setArmed] = useState(false);
  const inactive = disabled || busy;
  useEffect(() => {
    if (inactive) setArmed(false);
  }, [inactive]);

  return (
    <span className="fp-confirm" data-armed={armed || undefined}>
      <button
        type="button"
        className="fp-confirm-btn"
        aria-label={armed ? undefined : label}
        aria-describedby={describedBy}
        aria-busy={busy || undefined}
        disabled={inactive}
        onClick={(e) => {
          // The second click of a double click never confirms
          if (e.detail > 1) return;
          if (armed) {
            setArmed(false);
            onConfirm();
          } else setArmed(true);
        }}
        onBlur={() => setArmed(false)}
        onKeyDown={(e) => {
          if (e.key === "Escape" && armed) {
            e.stopPropagation();
            setArmed(false);
          }
        }}
      >
        {armed ? confirmLabel : children}
      </button>
      <span className="fp-visually-hidden" aria-live="polite">
        {armed ? `Press again to confirm.${note ? ` ${note}` : ""}` : ""}
      </span>
    </span>
  );
}
