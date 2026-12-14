import { useRef } from "react";
import { useEnterReveal } from "../motion/useMotion";
import { CloseIcon } from "./Icons";

interface Props {
  tone: "ok" | "err";
  text: string;
  onDismiss: () => void;
}

/** Transient outcome notice for the last action; drops in once when it appears. */
export function NoticeBanner({ tone, text, onDismiss }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEnterReveal(ref);

  return (
    <div ref={ref} role="status" className={`codaf-banner is-${tone}`} data-testid="action-banner">
      <span>{text}</span>
      <button
        type="button"
        className="btn-ghost btn-icon"
        aria-label="Dismiss notification"
        onClick={onDismiss}
      >
        <CloseIcon size={13} />
      </button>
    </div>
  );
}
