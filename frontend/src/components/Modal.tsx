import type { ReactNode, RefObject } from "react";
import { createPortal } from "react-dom";
import { focusEnd } from "./useModal";

/**
 * The place of a dialog in the page: a child of `document.body`, so all the rest can be inert. A
 * control at each end, which nobody sees, sends Tab round to the other end (#503). A key press in
 * a sandboxed frame never reaches the app, so this cannot be done with a key handler.
 */
export function ModalHost({ hostRef, isOpen, className, children }: { hostRef: RefObject<HTMLDivElement | null>; isOpen: boolean; className?: string; children: ReactNode }) {
  const edge = (to: "first" | "last") => (
    <span className="codaf-modal-edge" data-modal-edge="" tabIndex={isOpen ? 0 : -1} aria-hidden="true" onFocus={() => hostRef.current && focusEnd(hostRef.current, to)} />
  );
  return createPortal(
    <div className={className} ref={hostRef} data-modal="">
      {edge("last")}
      {children}
      {edge("first")}
    </div>,
    document.body
  );
}
