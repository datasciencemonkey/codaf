import { useEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { NOT_READY, type ValidationSummary } from "../api/validations";
import type { ApiError } from "../api/views";
import { MarkShape, type MarkKind } from "../floor/StateMark";
import { STAGES, type Stage } from "./words";

/**
 * Text someone else wrote: a model that watched the demo, or the partner. Always text nodes behind
 * the quotation rule, under a tag that says whose words they are (AGENTS.md invariant 9).
 */
export function Said({ by, children }: { by: "agent" | "tip" | "partner" | "either" | "copied"; children: ReactNode }) {
  return (
    <div className="fp-val-said">
      <div className="fp-val-said-text">{children}</div>
      <p className="fp-val-said-by">{by === "agent" ? "Agent-written text" : by === "tip" ? "Tip from the agent" : by === "partner" ? "Your words" : by === "copied" ? "You copied this in" : "Written by the agent or by you"}</p>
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
 * The four stages, in order. Each is a button: the one in progress is where the page opens, and
 * the others can be looked at any time without losing the next step above them.
 */
export function StageTrack({ stage, shown, sent, onShow }: { stage: Stage; shown: Stage; sent: boolean; onShow(stage: Stage): void }) {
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

/** A goal and no gate (#567): anything can be sent with less. */
export const GOAL = 60;

/** The score in its two parts: what is shown, and what the partner's word adds. An older server gives only the sum. */
export function Score({ of, brief = false }: { of: Pick<ValidationSummary, "score" | "score_shown" | "score_by_word">; brief?: boolean }) {
  const byWord = of.score_by_word ?? 0;
  const shown = of.score_shown ?? of.score - byWord;
  return (
    <div className="fp-val-score" data-brief={brief || undefined}>
      <p>
        Score <strong className="fp-val-score-n">{of.score}</strong> of 100
      </p>
      <div className="fp-val-meter" aria-hidden="true">
        <span className="fp-val-meter-fill" style={{ transform: `scaleX(${shown / 100})` }} />
        <span className="fp-val-meter-word" style={{ left: `${shown}%`, width: `${byWord}%` }} />
        <span className="fp-val-meter-goal" style={{ left: `${GOAL}%` }} />
      </div>
      <p className="fp-val-note fp-val-score-parts">
        <span data-part="shown">{shown} shown</span> <span data-part="word">{byWord} by your word</span>
      </p>
      {!brief && <p className="fp-val-note">{GOAL} is a good goal. You can send with less. A Databricks partner engineer decides.</p>}
    </div>
  );
}
