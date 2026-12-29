import { useId, useRef } from "react";
import { InterviewCard } from "./InterviewCard";
import { usePage } from "./page";
import { Go, Outcome, Panel } from "./parts";
import { focusField, useArrive, type Place } from "./unsaved";
import { useDoing, useDraft } from "./useValidation";
import { readUserAgent } from "./userAgent";

/** What the pasted User-Agent will be used for, or what is wrong with it, as it is typed. */
export function UserAgentField({ value, onChange }: { value: string; onChange(value: string): void }) {
  const id = useId();
  const read = readUserAgent(value);
  const wrong = read !== null && "problem" in read;
  return (
    <div className="fp-val-field">
      <label htmlFor={id}>The User-Agent your product sends (optional)</label>
      <input id={id} className="fp-val-input fp-val-mono" value={value} placeholder="Acme_Sync/1.2" autoComplete="off" autoCapitalize="none" spellCheck={false}
        maxLength={2048} aria-invalid={wrong} aria-describedby={`${id}-note`} onChange={(e) => onChange(e.target.value)} />
      <p className="fp-val-note" id={`${id}-note`} data-tone={wrong ? "warn" : undefined} aria-live="polite">
        {read === null
          ? "Paste it exactly as it is sent."
          : "problem" in read
            ? read.problem
            : `We will look for ${read.product} in your logs or your code, if you share them.`}
      </p>
    </div>
  );
}

/** The User-Agent alone, to search the logs for. */
export function UserAgentForm({ place }: { place: Place }) {
  const { id: validation, view, write } = usePage();
  const [text, setText, saved] = useDraft(`${validation}:agent`, view.user_agent_product ?? "", place);
  const { busy, error, run } = useDoing();
  const read = readUserAgent(text);
  const product = read && "product" in read ? read.product : null;
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (product) void run(() => write((api, id) => api.setUserAgent(id, product))).then((ok) => ok && saved());
      }}
    >
      <UserAgentField value={text} onChange={setText} />
      <div className="fp-val-row fp-val-actions">
        <Go primary={false} busy={busy} busyLabel="Saving" disabled={!product}>
          Save the User-Agent
        </Go>
      </div>
      <Outcome error={error} />
    </form>
  );
}

/** Stage one once it is saved: the card, with a way to change it. `opened` counts the presses elsewhere that lead to its fields. */
export function DescribePanel({ opened, onAccepted }: { opened: number; onAccepted(): void }) {
  const box = useRef<HTMLDivElement>(null);
  useArrive((l) => l.place?.kind === "describe", (going) => {
    going.done();
    focusField(() => box.current);
  });
  return (
    <Panel title="What your product does">
      <div ref={box} tabIndex={-1}><InterviewCard primary={false} opened={opened} onAccepted={onAccepted} /></div>
    </Panel>
  );
}
