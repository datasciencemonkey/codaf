import { useEffect, useId, useRef, type ReactNode } from "react";
import { CloseIcon } from "../components/Icons";
import { useOverlayPresence } from "../motion/useMotion";

/**
 * The Floor's overlay frame (spec §2.6, §2.7): a popover under the top bar or a sheet from the
 * right edge (full screen on a phone). Escape and the backdrop close it; focus moves in on
 * open and the caller's trigger gets it back. Presence motion is the shared `useOverlayPresence`.
 */
export function Overlay({
  open,
  kind,
  title,
  onClose,
  children,
}: {
  open: boolean;
  kind: "popover" | "sheet";
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const titleId = useId();
  const { present, backdropRef, panelRef } = useOverlayPresence<HTMLDivElement, HTMLDivElement>(open);
  const returnTo = useRef<HTMLElement | null>(null);

  // Focus moves into the panel on open and back to whatever opened it on close
  useEffect(() => {
    if (!open) return;
    returnTo.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    panelRef.current?.focus();
    return () => returnTo.current?.focus();
  }, [open, panelRef]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!present) return null;
  return (
    <div
      className={kind === "sheet" ? "fp-overlay fp-overlay-sheet" : "fp-overlay fp-overlay-popover"}
      ref={backdropRef}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="fp-overlay-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        ref={panelRef}
      >
        <header className="fp-overlay-head">
          <h2 className="fp-overlay-title" id={titleId}>
            {title}
          </h2>
          <button type="button" className="fp-icon-btn" aria-label={`Close ${title}`} onClick={onClose}>
            <CloseIcon size={14} />
          </button>
        </header>
        <div className="fp-overlay-body">{children}</div>
      </div>
    </div>
  );
}
