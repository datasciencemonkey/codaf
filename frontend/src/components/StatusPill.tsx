import { useRef, type ReactNode } from "react";
import { useStatusPulse } from "../motion/useMotion";

interface Props {
  tone: "ok" | "warn" | "neutral";
  /** The state this pill reports; its dot pulses once whenever this changes. */
  value: string;
  children: ReactNode;
}

/** Rail status pill whose dot acknowledges a state flip (e.g. Worker ACTIVE → PAUSED). */
export function StatusPill({ tone, value, children }: Props) {
  const dotRef = useRef<HTMLSpanElement | null>(null);
  useStatusPulse(dotRef, value);

  return (
    <span className={tone === "neutral" ? "codaf-pill" : `codaf-pill is-${tone}`}>
      <span className="codaf-dot" ref={dotRef} />
      {children}
    </span>
  );
}
