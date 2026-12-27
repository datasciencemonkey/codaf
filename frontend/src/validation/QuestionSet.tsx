import { useEffect, useId, useRef, useState } from "react";
import type { Fact } from "../api/validations";
import { usePage } from "./page";
import { Go, Outcome, Panel } from "./parts";
import { GROUP, itemsBehind, itemsLeft, questionsFor } from "./questions";
import { useDoing } from "./useValidation";
import { clock } from "./words";

type Answers = Record<string, boolean>;

function YesNo({ fact, value, because, saved, busy, onChange }: { fact: Fact; value: boolean | undefined; because?: string; saved: boolean; busy: boolean; onChange(value: boolean): void }) {
  // Taken from what they showed us, and not answered by them: chosen, but said to be ours
  const assumed = because !== undefined && value === undefined;
  const id = useId();
  return (
    <div className="fp-val-question" role="radiogroup" aria-labelledby={`${id}-q`}>
      <p id={`${id}-q`}>{fact.question}</p>
      {(because || saved) && <p className="fp-val-note">{saved ? "Saved." : because}</p>}
      <div className="fp-val-yesno">
        {([true, false] as const).map((v) => (
          <label key={String(v)} data-on={value === v || undefined} data-assumed={(assumed && v) || undefined}>
            <input type="radio" name={id} disabled={busy} checked={value === v || (assumed && v)} onChange={() => onChange(v)} onClick={() => { if (assumed && v) onChange(v); }}
              // Space on a radio that is already chosen fires nothing at all in Chrome
              onKeyDown={(e) => {
                if (!assumed || !v || e.key !== " ") return;
                e.preventDefault();
                onChange(v);
              }} />
            {v ? (assumed ? "Yes, assumed" : "Yes") : "No"}
          </label>
        ))}
      </div>
    </div>
  );
}

/**
 * The questions of a group, held from the first answer until all are saved: each saved answer
 * changes which questions come next, and that must not take away the ones being worked on.
 */
function useHeld(next: readonly Fact[]) {
  const { view } = usePage();
  const [held, setHeld] = useState<readonly string[] | null>(null);
  const ids = next.map((f) => f.fact_id);
  const facts = held ? view.facts.filter((f) => held.includes(f.fact_id)).sort((a, b) => held.indexOf(a.fact_id) - held.indexOf(b.fact_id)) : next;
  return { facts, hold: () => setHeld((now) => now ?? ids), release: () => setHeld(null) };
}

/**
 * Saves the answers of one group. A no needs a reason, asked once for all of them. They are saved
 * one by one, so some can be saved and the next refused: then it says so, and saves the rest. Nothing
 * can be changed while they are being saved, or the change would be lost.
 */
function Group({ facts, because, onTouch, onSaved }: { facts: readonly Fact[]; because?: Readonly<Record<string, string>>; onTouch?(): void; onSaved?(tookOff: number): void }) {
  const { view, write } = usePage();
  const [answers, setAnswers] = useState<Answers>(() => Object.fromEntries(facts.flatMap((f) => (f.value === null ? [] : [[f.fact_id, f.value]]))));
  const [reason, setReason] = useState(() => facts.find((f) => f.reason)?.reason ?? "");
  const { busy, error, run } = useDoing();
  const [saved, setSaved] = useState({ done: 0, of: 0 });
  const start = useRef<number | null>(null);
  // Saving locks what had focus, which drops it: after a refusal it goes back
  const focused = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (busy || !focused.current) return;
    if (document.activeElement === document.body) focused.current.focus();
    focused.current = null;
  }, [busy]);
  const id = useId();
  const changed = facts.filter((f) => answers[f.fact_id] !== undefined && (answers[f.fact_id] !== f.value || (answers[f.fact_id] === false && reason.trim() !== f.reason)));
  const no = facts.some((f) => answers[f.fact_id] === false);
  const partly = error !== null && saved.done > 0;
  const ready = changed.length > 0 && (!no || reason.trim() !== "");
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        focused.current = document.activeElement instanceof HTMLElement && e.currentTarget.contains(document.activeElement) ? document.activeElement : null;
        start.current ??= itemsLeft(view);
        const [before, of] = [start.current, saved.done + changed.length];
        let [after, done] = [before, saved.done];
        onTouch?.();
        void run(async () => {
          for (const f of changed) {
            after = itemsLeft(await write((api, v) => api.setFact(v, f.fact_id, answers[f.fact_id], answers[f.fact_id] ? undefined : reason.trim())));
            done += 1;
            setSaved({ done, of });
          }
        }).then((ok) => {
          if (!ok) return;
          start.current = null;
          setSaved({ done: 0, of: 0 });
          onSaved?.(before - after);
        });
      }}
    >
      <div className="fp-val-questions">
        {facts.map((f) => (
          <YesNo key={f.fact_id} fact={f} value={answers[f.fact_id]} because={because?.[f.fact_id]} saved={partly && !changed.includes(f) && answers[f.fact_id] !== undefined} busy={busy} onChange={(v) => {
            onTouch?.();
            setAnswers((a) => ({ ...a, [f.fact_id]: v }));
          }} />
        ))}
      </div>
      {no && (
        <div className="fp-val-field">
          <label htmlFor={id}>Why not? One line, for the partner engineer</label>
          <input id={id} className="fp-val-input" value={reason} maxLength={1000} disabled={busy} onChange={(e) => setReason(e.target.value)} />
          {reason === "" && !busy && (
            <button type="button" className="fp-val-quiet fp-val-start" onClick={() => setReason("Our product does not do this.")}>Use “Our product does not do this.”</button>
          )}
        </div>
      )}
      <div className="fp-val-row fp-val-actions">
        <Go primary={false} busy={busy} busyLabel="Saving" disabled={!ready}>{partly ? "Save the rest" : "Save answers"}</Go>
        <p className="fp-val-note">{no && !reason.trim() ? "Say why not first." : "Not sure about one? Leave it empty: its items stay on your list."}</p>
      </div>
      <Outcome error={error} />
      {partly && <p className="fp-val-note" role="status">{saved.done} of {saved.of} answers saved. The rest are still here.</p>}
    </form>
  );
}

const off = (n: number) => `${n} ${n === 1 ? "item" : "items"}`;

/**
 * A few yes/no questions that can shorten the checklist (#379). Only ones where a "no" takes
 * something off are asked, three at a time; what the demo or the description already says is taken
 * as a yes and can be corrected below.
 */
export function QuestionsPanel({ open = false }: { open?: boolean }) {
  const { view, editable } = usePage();
  const { ask, mentioned, answered } = questionsFor(view);
  const [later, setLater] = useState<readonly string[]>([]);
  const [took, setTook] = useState<{ off: number } | null>(null);
  const said = useRef<HTMLParagraphElement>(null);
  // The answers that had focus are gone once saved: what came of them is next to read
  useEffect(() => {
    if (took && document.activeElement === document.body) said.current?.focus();
  }, [took]);
  const waiting = ask.filter((f) => !later.includes(f.fact_id));
  const asked = useHeld(waiting.slice(0, GROUP));
  const taken = useHeld(mentioned.map((m) => m.fact));
  const now = asked.facts;
  const done = (group: { release(): void }) => (off: number) => {
    group.release();
    setTook({ off });
  };
  // The reason stays beside a question that was just answered, until its group is done
  const because = useRef<Record<string, string>>({});
  for (const m of mentioned) because.current[m.fact.fact_id] = `“${m.word}” ${m.at === null ? "is in your description" : `is at ${clock(m.at)} in your demo`}.`;
  const most = new Set(now.flatMap((f) => itemsBehind(f.fact_id, view.items).map((i) => i.item_id))).size;
  if (view.facts.length === 0 || (!editable && answered.length === 0)) return null;
  return (
    <Panel
      title={now.length > 0 ? "Make your list shorter" : "Your answers"}
      note={
        !editable ? undefined
        : now.length > 0
          ? `Answering no here can take up to ${off(most)} off your list. ${waiting.some((f) => !now.includes(f)) ? "There may be a few more after these." : "These are the last ones."}`
          : later.length > 0 ? "You skipped the rest, so their items stay on your list." : "Nothing more to ask."
      }
      action={
        now.length > 0 && editable ? (
          <button type="button" className="fp-text-btn" onClick={() => { setLater([...later, ...now.map((f) => f.fact_id)]); asked.release(); setTook(null); }}>Skip these</button>
        ) : later.length > 0 && editable ? (
          <button type="button" className="fp-val-quiet" onClick={() => setLater([])}>Ask me again</button>
        ) : undefined
      }
    >
      <p className="fp-val-took" role="status" tabIndex={-1} ref={said}>{took === null ? "" : took.off > 0 ? `Saved. That took ${off(took.off)} off your list.` : "Saved."}</p>
      {editable && now.length > 0 && <Group key={now.map((f) => f.fact_id).join()} facts={now} onTouch={asked.hold} onSaved={done(asked)} />}
      {editable && taken.facts.length > 0 && (
        <details className="fp-val-fold">
          <summary>{taken.facts.length} taken as yes from what you showed us</summary>
          <Group key={taken.facts.map((f) => f.fact_id).join()} facts={taken.facts} because={because.current} onTouch={taken.hold} onSaved={done(taken)} />
        </details>
      )}
      {answered.length > 0 && (
        <details className="fp-val-fold" open={open || undefined}>
          <summary>{answered.length} answered</summary>
          {editable ? (
            answered.map((f) => <Answered key={f.fact_id} fact={f} />)
          ) : (
            <ul className="fp-val-points">{answered.map((f) => <li className="fp-val-answer" key={f.fact_id}>{f.question} {f.value ? "Yes." : `No. ${f.reason}`}</li>)}</ul>
          )}
        </details>
      )}
    </Panel>
  );
}

/** One saved answer, with a way to change it; each keeps its own reason. */
function Answered({ fact }: { fact: Fact }) {
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  return (
    <div className="fp-val-answer">
      <div className="fp-val-row">
        <p>
          {fact.question} <strong>{fact.value ? "Yes" : "No"}</strong>
          {fact.reason && <span className="fp-val-note"> {fact.reason}</span>}
        </p>
        <button ref={toggle} type="button" className="fp-text-btn" aria-expanded={open} aria-label={`${open ? "Close" : "Change"}: ${fact.question}`} onClick={() => setOpen(!open)}>{open ? "Close" : "Change"}</button>
      </div>
      {open && <Group facts={[fact]} onSaved={() => { setOpen(false); toggle.current?.focus(); }} />}
    </div>
  );
}
