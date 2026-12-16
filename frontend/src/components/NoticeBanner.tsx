import { useRef } from "react";
import { useEnterReveal } from "../motion/useMotion";
import { CloseIcon } from "./Icons";

interface Props {
  tone: "ok" | "warn" | "err";
  text: string;
  onDismiss: () => void;
}

/** A warn notice borrows the warning alert's tint: `.codaf-banner` has only ok and err skins. */
const TONE_CLASS: Record<Props["tone"], string> = {
  ok: "codaf-banner is-ok",
  warn: "codaf-banner codaf-alert is-warning",
  err: "codaf-banner is-err",
};

/** Transient outcome notice for the last action; drops in once when it appears. */
export function NoticeBanner({ tone, text, onDismiss }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEnterReveal(ref);

  return (
    <div
      ref={ref}
      role="status"
      className={TONE_CLASS[tone]}
      data-tone={tone}
      data-testid="action-banner"
    >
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
