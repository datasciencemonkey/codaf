import { useContext, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { ChecklistItem, Fact } from "../api/validations";
import { usePage } from "./page";
import { Go, Outcome, Panel } from "./parts";
import { answerFirst, becauseOf, GROUP, itemsBehind, itemsLeft, mention, questionsFor } from "./questions";
import { choose, drop, focusField, InStep, leave, takeOver, useArrive, useChoices } from "./unsaved";
import { useDoing } from "./useValidation";

// The choices are shared (`unsaved.ts`): a question can be on the page twice, in an open row and in the list, and both show the
// same choice, or the last one saved would win without a word (#480). Only the form it was made in saves it, asks for its reason,
// and a reason given in one place is never stored for a choice made in another. When that form goes and nobody saved it or
// gave it up, the choice goes on in the next form with that question, together with its reason (#511).

function YesNo({ fact, value, because, elsewhere, said, saved, busy, onChange, onGone }: { fact: Fact; value: boolean | undefined; because?: string; elsewhere: boolean; said: boolean; saved: boolean; busy: boolean; onChange(value: boolean): void; onGone(): void }) {
  // Taken from what they showed us, and not answered by them: chosen, but said to be ours
  const assumed = because !== undefined && value === undefined;
  const id = useId();
  const gone = useRef(onGone);
  gone.current = onGone;
  useLayoutEffect(() => () => gone.current(), []);
  return (
    <div className="fp-val-question" role="radiogroup" aria-labelledby={`${id}-q`}>
      {said ? <p>Your answer<span className="fp-visually-hidden" id={`${id}-q`}>{fact.question}</span></p> : <p id={`${id}-q`}>{fact.question}</p>}
      {(because || saved || elsewhere) && <p className="fp-val-note">{saved ? "Saved." : elsewhere ? "You chose this in another place on this page. Save it there, or choose here." : because}</p>}
      <div className="fp-val-yesno">
        {([true, false] as const).map((v) => (
          <label key={String(v)} data-on={value === v || undefined} data-assumed={(assumed && v) || undefined}>
            <input type="radio" name={id} disabled={busy} checked={value === v || (assumed && v)} onChange={() => onChange(v)} onClick={() => { if ((assumed && v) || (elsewhere && value === v)) onChange(v); }}
              // Space on a radio that is already chosen fires nothing at all in Chrome
              onKeyDown={(e) => {
                if (e.key !== " " || !((assumed && v) || (elsewhere && value === v))) return;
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
 * changes which questions come next, and that must not take away the ones being worked on. Only one
 * that the next step asked goes (`elsewhere`): a choice left here would replace the answer given there.
 */
function useHeld(next: readonly Fact[], elsewhere: ReadonlySet<string>) {
  const { view } = usePage();
  const [held, setHeld] = useState<readonly string[] | null>(null);
  const ids = next.map((f) => f.fact_id);
  const kept = held ? view.facts.filter((f) => held.includes(f.fact_id) && !elsewhere.has(f.fact_id)).sort((a, b) => held.indexOf(a.fact_id) - held.indexOf(b.fact_id)) : [];
  const holding = held !== null && kept.length > 0;
  // `key` stays while a group is held, so the choices in it do too
  return { facts: holding ? kept : next, key: (holding ? held : ids).join(), hold: () => setHeld(holding ? held : ids), release: () => setHeld(null) };
}

/**
 * Saves the answers of one group. A no needs a reason, asked once for all of them. They are saved
 * one by one, so some can be saved and the next refused: then it says so, and saves the rest. Nothing
 * can be changed while they are being saved, or the change would be lost. `primary`: it is the next
 * step, whose title has the question already.
 */
export function Group({ facts, because, primary = false, note = "Not sure about one? Leave it empty: its items stay on your list.", onTouch, onSaved }: { facts: readonly Fact[]; primary?: boolean; note?: string; because?: Readonly<Record<string, string>>; onTouch?(): void; onSaved?(tookOff: number): void }) {
  const { id: validation, view, write } = usePage();
  const form = useId();
  const inStep = useContext(InStep);
  const choices = useChoices(validation);
  const mine = (f: Fact) => choices[f.fact_id]?.by === form;
  const answers: Readonly<Record<string, boolean>> = Object.fromEntries(facts.flatMap((f) => {
    const value = choices[f.fact_id]?.value ?? f.value;
    return value === null ? [] : [[f.fact_id, value]];
  }));
  // Saved here: these follow a new reason. An answer given in another place keeps its own
  const [own, setOwn] = useState<readonly string[]>(() => facts.filter((f) => f.value !== null).map((f) => f.fact_id));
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
  const here = (f: Fact) => mine(f) || (own.includes(f.fact_id) && !choices[f.fact_id]);
  const changed = facts.filter((f) => here(f) && (answers[f.fact_id] !== f.value || (answers[f.fact_id] === false && reason.trim() !== f.reason)));
  const nos = facts.filter((f) => here(f) && answers[f.fact_id] === false).map((f) => f.fact_id);
  const no = nos.length > 0;
  // A reason stays only while a question it was typed for still has a no: the next no is about another one
  const [reasonFor, setReasonFor] = useState<readonly string[]>(() => facts.map((f) => f.fact_id));
  if (facts.length > 1 && reason !== "" && !nos.some((f) => reasonFor.includes(f))) setReason("");
  const explain = (text: string) => {
    setReason(text);
    setReasonFor(nos);
  };
  // Chosen in a form that is gone: it goes on here, with its reason. One with another reason waits until this one is saved
  useLayoutEffect(() => {
    const left = facts.filter((f) => f.value === null && choices[f.fact_id]?.by === "").map((f) => f.fact_id);
    const why = left.map((f) => choices[f].reason).find(Boolean);
    if (left.length === 0 || (why && reason && why !== reason)) return;
    onTouch?.();
    takeOver(validation, left, form, inStep);
    if (!why || reason) return;
    setReason(why);
    setReasonFor(left);
  });
  const unexplained = no && !reason.trim();
  const partly = error !== null && saved.done > 0;
  const ready = changed.length > 0 && !unexplained;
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
            drop(validation, f.fact_id, form); // unless it was changed in the other place meanwhile
            setOwn((before) => [...before, f.fact_id]);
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
          <YesNo key={f.fact_id} fact={f} value={answers[f.fact_id]} because={because?.[f.fact_id]} elsewhere={choices[f.fact_id] !== undefined && !mine(f)} said={primary} saved={partly && !changed.includes(f) && answers[f.fact_id] !== undefined} busy={busy} onChange={(v) => {
            onTouch?.();
            choose(validation, f.fact_id, v, form, inStep);
          }} onGone={() => (f.value === null ? leave(validation, f.fact_id, form, reason) : drop(validation, f.fact_id, form))} />
        ))}
      </div>
      {no && (
        <div className="fp-val-field">
          <label htmlFor={id}>Why not? One line{nos.length > 1 ? ` for all ${nos.length} answers with no` : ""}, for the partner engineer</label>
          <input id={id} className="fp-val-input" value={reason} maxLength={1000} disabled={busy} onChange={(e) => explain(e.target.value)} />
          {reason === "" && !busy && (
            <button type="button" className="fp-val-quiet fp-val-start" onClick={() => explain("Our product does not do this.")}>Use “Our product does not do this.”</button>
          )}
        </div>
      )}
      <div className="fp-val-row fp-val-actions">
        <Go primary={primary} busy={busy} busyLabel="Saving" disabled={!ready}>{partly ? "Save the rest" : facts.length === 1 ? "Save my answer" : "Save answers"}</Go>
        {/* Always there, so that a screen reader hears it when it comes: the button beside it is off */}
        <p className="fp-val-note"><span role="status">{unexplained ? "Say why not first." : ""}</span>{unexplained ? "" : note}</p>
      </div>
      <Outcome error={error} />
      {partly && <p className="fp-val-note" role="status">{saved.done} of {saved.of} answers saved. The rest are still here.</p>}
    </form>
  );
}

/**
 * The question an item depends on, where the item is (#455). Nothing is chosen for the partner here:
 * the app took it as a yes, and that is said in words.
 */
export function ItemQuestion({ fact, item, primary = false }: { fact: Fact; item: ChecklistItem; primary?: boolean }) {
  const { view } = usePage();
  const said = mention(fact.fact_id, view);
  const against = answerFirst(item, view.facts);
  return (
    <div className="fp-val-ask-first">
      <p className="fp-val-note">
        {said ? `${becauseOf(said)} So the app took it as a yes. You have not said so yourself.` : "Nobody answered this yet, so it counts as a yes for now."}
        {against ? " Something you showed speaks against the item. That counts only if you say yes." : ""}
      </p>
      <Group key={fact.fact_id} facts={[fact]} primary={primary}
        note={`A no takes the item off your list, and the partner engineer reads why.${against ? " The package still says what spoke against it." : ""}`} />
    </div>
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
  const all = questionsFor(view);
  // The step above asks this one: not twice on one page
  const inStep = view.next_step.fact_id;
  const askedAbove = useRef(new Set<string>());
  if (inStep) askedAbove.current.add(inStep);
  const answeredAbove = new Set(view.facts.filter((f) => f.fact_id === inStep || (f.value !== null && askedAbove.current.has(f.fact_id))).map((f) => f.fact_id));
  // Chosen in a form that is gone: first here, whatever else there is to ask
  const choices = useChoices(view.validation_id);
  // Until it is saved, also once a form here has it: or the group would change under the partner
  const kept = useRef(new Set<string>());
  for (const f of view.facts) if (choices[f.fact_id]?.by === "") kept.current.add(f.fact_id);
    else if (!choices[f.fact_id]) kept.current.delete(f.fact_id);
  const panel = useRef<HTMLElement>(null);
  useArrive((l) => l.place === null, (going) => {
    going.done();
    focusField(() => panel.current);
  });
  const left = view.facts.filter((f) => f.value === null && f.fact_id !== inStep && kept.current.has(f.fact_id) && choices[f.fact_id]);
  const ask = [...left, ...all.ask.filter((f) => f.fact_id !== inStep && !left.includes(f))];
  const mentioned = all.mentioned.filter((m) => m.fact.fact_id !== inStep && !left.includes(m.fact));
  const { answered } = all;
  const [later, setLater] = useState<readonly string[]>([]);
  const [took, setTook] = useState<{ off: number } | null>(null);
  const said = useRef<HTMLParagraphElement>(null);
  // The answers that had focus are gone once saved: what came of them is next to read
  useEffect(() => {
    if (took && document.activeElement === document.body) said.current?.focus();
  }, [took]);
  const waiting = ask.filter((f) => left.includes(f) || !later.includes(f.fact_id));
  const asked = useHeld(waiting.slice(0, GROUP), answeredAbove);
  const taken = useHeld(mentioned.map((m) => m.fact), answeredAbove);
  const now = asked.facts;
  const done = (group: { release(): void }) => (off: number) => {
    group.release();
    setTook({ off });
  };
  // The reason stays beside a question that was just answered, until its group is done
  const because = useRef<Record<string, string>>({});
  for (const m of mentioned) because.current[m.fact.fact_id] = becauseOf(m);
  const most = new Set(now.flatMap((f) => itemsBehind(f.fact_id, view.items).map((i) => i.item_id))).size;
  if (view.facts.length === 0 || (!editable && answered.length === 0)) return null;
  if (inStep && now.length + taken.facts.length + answered.length + later.length === 0) return null;
  return (
    <Panel
      ref={panel}
      title={now.length > 0 ? "Make your list shorter" : "Your answers"}
      note={
        !editable ? undefined
        : now.length > 0
          ? most === 0 ? undefined : `Answering no here can take up to ${off(most)} off your list. ${waiting.some((f) => !now.includes(f)) ? "There may be a few more after these." : "These are the last ones."}`
          : later.length > 0 ? "You skipped the rest, so their items stay on your list." : inStep ? "The next step above asks one more." : "Nothing more to ask."
      }
      action={
        now.length > 0 && editable ? (
          <button type="button" className="fp-text-btn" onClick={() => { now.forEach((f) => choices[f.fact_id] && drop(view.validation_id, f.fact_id, choices[f.fact_id].by)); setLater([...later, ...now.map((f) => f.fact_id)]); asked.release(); setTook(null); }}>Skip these</button>
        ) : later.length > 0 && editable ? (
          <button type="button" className="fp-val-quiet" onClick={() => setLater([])}>Ask me again</button>
        ) : undefined
      }
    >
      <p className="fp-val-took" role="status" tabIndex={-1} ref={said}>{took === null ? "" : took.off > 0 ? `Saved. That took ${off(took.off)} off your list.` : "Saved."}</p>
      {editable && now.length > 0 && <Group key={asked.key} facts={now} onTouch={asked.hold} onSaved={done(asked)} />}
      {editable && taken.facts.length > 0 && (
        <details className="fp-val-fold">
          <summary>{taken.facts.length} taken as yes from what you showed us</summary>
          <Group key={taken.key} facts={taken.facts} because={because.current} onTouch={taken.hold} onSaved={done(taken)} />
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
