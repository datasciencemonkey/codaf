import { useId, useRef, type ReactNode } from "react";
import { CloseIcon } from "../components/Icons";
import { ModalHost } from "../components/Modal";
import { useModal } from "../components/useModal";
import { useOverlayPresence } from "../motion/useMotion";

/**
 * The Floor's overlay frame (spec §2.6, §2.7): a popover under the top bar or a sheet from the
 * right edge (full screen on a phone). Escape and the backdrop close it. `useModal` keeps the focus
 * in it and the page behind it inert. Presence motion is the shared `useOverlayPresence`.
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
  const hostRef = useRef<HTMLDivElement | null>(null);
  useModal({ isOpen: open, hostRef, focusRef: panelRef, onClose });

  if (!present) return null;
  return (
    <ModalHost hostRef={hostRef} isOpen={open} className="fp-shell fp-over">
      <div
        className={kind === "sheet" ? "fp-overlay fp-overlay-sheet" : "fp-overlay fp-overlay-popover"}
        ref={backdropRef}
        inert={!open}
        onMouseDown={(e) => {
          if (e.target !== e.currentTarget) return;
          // The press would take the focus away again from where closing puts it
          e.preventDefault();
          onClose();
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
    </ModalHost>
  );
}
