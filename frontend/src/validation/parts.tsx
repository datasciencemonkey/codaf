import { useEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { NOT_READY, type ValidationStage } from "../api/validations";
import type { ApiError } from "../api/views";
import { MarkShape, type MarkKind } from "../floor/StateMark";
import { STAGES } from "./words";

/**
 * Text someone else wrote: a model that watched the demo, or the partner. Always text nodes behind
 * the quotation rule, under a tag that says whose words they are (AGENTS.md invariant 9).
 */
export function Said({ by, children }: { by: "agent" | "partner" | "either" | "copied"; children: ReactNode }) {
  return (
    <div className="fp-val-said">
      <div className="fp-val-said-text">{children}</div>
      <p className="fp-val-said-by">{by === "agent" ? "Agent-written text" : by === "partner" ? "Your words" : by === "copied" ? "You copied this in" : "Written by the agent or by you"}</p>
    </div>
  );
}

/** A drawn state mark on its own; the word beside it says the same. */
export function Mark({ kind, size = 16 }: { kind: MarkKind; size?: number }) {
  return (
    <svg className="fp-val-mark" data-mark={kind} viewBox="0 0 16 16" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true" focusable="false">
      <MarkShape mark={kind} />
    </svg>
  );
}

/** What a write said when it did not work. A part that is still to come is said calmly. */
export function Outcome({ error }: { error: ApiError | null }) {
  if (!error) return null;
  if (error.code === NOT_READY) {
    return (
      <p className="fp-val-soon" role="status">
        This part of the app is not ready yet. Everything you entered so far is saved.
      </p>
    );
  }
  return (
    <p className="fp-val-error" role="alert">
      {error.message}
    </p>
  );
}

/** The one action of a form: Lava as the page's next step, an ink fill anywhere else. */
export function Go({
  primary,
  busy = false,
  disabled = false,
  busyLabel,
  type = "submit",
  onClick,
  children,
}: {
  primary: boolean;
  busy?: boolean;
  disabled?: boolean;
  busyLabel?: string;
  type?: "submit" | "button";
  onClick?(): void;
  children: ReactNode;
}) {
  return (
    <button type={type} className={primary ? "fp-next-action fp-val-go" : "fp-val-ink fp-val-go"} disabled={disabled || busy} aria-busy={busy || undefined} onClick={onClick}>
      {busy && busyLabel ? busyLabel : children}
    </button>
  );
}

export function Copy({ text, label = "Copy", primary = false }: { text: string; label?: string; primary?: boolean }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const back = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(back.current), []);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
    window.clearTimeout(back.current);
    back.current = window.setTimeout(() => setState("idle"), 2000);
  };
  return (
    <button type="button" className={primary ? "fp-next-action fp-val-go" : "fp-val-quiet"} onClick={() => void copy()}>
      <span aria-live="polite">{state === "copied" ? "Copied" : state === "failed" ? "Select it and copy" : label}</span>
    </button>
  );
}

/**
 * The five stages, in order. Each is a button: the one in progress is where the page opens, and
 * the others can be looked at any time without losing the next step above them.
 */
export function StageTrack({ stage, shown, sent, onShow }: { stage: ValidationStage; shown: ValidationStage; sent: boolean; onShow(stage: ValidationStage): void }) {
  const now = STAGES.findIndex((s) => s.id === stage);
  return (
    <nav aria-label="Stages">
      <ol className="fp-val-track">
        {STAGES.map((s, i) => {
          const state = i < now || sent ? "done" : i === now ? "now" : "todo";
          return (
            <li className="fp-val-station" data-state={state} data-shown={s.id === shown || undefined} key={s.id}>
              <button type="button" className="fp-val-station-btn" aria-current={i === now ? "step" : undefined} aria-pressed={s.id === shown} onClick={() => onShow(s.id)}>
                <span className="fp-val-node" aria-hidden="true" />
                <span className="fp-val-station-name">{s.name}</span>
                <span className="fp-visually-hidden">{state === "done" ? "done" : state === "now" ? "in progress" : "to come"}</span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

/** A section of the page below the next step. */
/** With a `ref` the page can bring the reader here, with the keyboard. */
export function Panel({ title, note, action, ref, children }: { title: string; note?: ReactNode; action?: ReactNode; ref?: Ref<HTMLElement>; children?: ReactNode }) {
  return (
    <section className="fp-val-panel" aria-label={title} ref={ref} tabIndex={ref ? -1 : undefined}>
      <div className="fp-val-panel-head">
        <h3 className="fp-val-panel-title">{title}</h3>
        {action}
      </div>
      {note && <p className="fp-val-note">{note}</p>}
      {children}
    </section>
  );
}

/** Where 60 is. Below it nothing can be sent; above it a must-have item can still stop it. */
export const SEND_FROM = 60;

export function Score({ score, brief = false }: { score: number; brief?: boolean }) {
  return (
    <div className="fp-val-score" data-brief={brief || undefined}>
      <p>
        Score <strong className="fp-val-score-n">{score}</strong> of 100
      </p>
      <div className="fp-val-meter" aria-hidden="true">
        <span className="fp-val-meter-fill" style={{ transform: `scaleX(${score / 100})` }} />
        <span className="fp-val-meter-from" style={{ left: `${SEND_FROM}%` }} />
      </div>
      {!brief && (
        <p className="fp-val-note">
          The mark is {SEND_FROM}, where you can send. The score shows how complete your evidence is. It is an incentive, never a pass:
          a Databricks partner engineer decides.
        </p>
      )}
    </div>
  );
}
