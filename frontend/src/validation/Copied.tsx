import { useEffect, useId, useRef, useState, type Ref } from "react";
import type { CopiedQuestion } from "../api/validations";
import { ConfirmButton } from "../floor/ConfirmButton";
import { OlderPackage } from "./OlderPackage";
import { usePage } from "./page";
import { Go, Outcome, Panel, Said } from "./parts";
import { focusIsFree, goToStep } from "./StepCard";
import { focusField, useArrive } from "./unsaved";
import { useDoing, useDraft } from "./useValidation";
import { nameText } from "./words";

/**
 * What Databricks asks after a send (#451). The app has no link to Databricks: all it has is what the
 * partner pasted, so every word here calls it their copy.
 */

/** As the server limits them. */
const MOST = 4000;
const AT_ONCE = 20;

interface Entry {
  words: string;
  /** "" until one is chosen. */
  about: string;
}
const EMPTY: Entry = { words: "", about: "" };
const NO_ITEM = "none";

function entriesOf(draft: string): Entry[] {
  try {
    const found: unknown = JSON.parse(draft);
    if (Array.isArray(found) && found.length > 0 && found.every((e) => typeof e?.words === "string" && typeof e?.about === "string")) return found as Entry[];
  } catch {
    // Nothing was kept
  }
  return [EMPTY];
}

/** Paste a question, or several, and say what each is about. `onOpened`: this opens the next check, and the question is there to answer. */
function CopyIn({ onOpened, onDone }: { onOpened?(): void; onDone?(): void }) {
  const { id: validation, view, write } = usePage();
  const [draft, setDraft, saved] = useDraft(`${validation}:copied`, "", { kind: "pasted" });
  const entries = entriesOf(draft);
  const { busy, error, run } = useDoing();
  const id = useId();
  const put = (at: number, over: Partial<Entry>) => {
    const next = entries.map((e, i) => (i === at ? { ...e, ...over } : e));
    setDraft(next.some((e) => e.words.trim()) || next.length > 1 ? JSON.stringify(next) : "");
  };
  // An item that a new checklist does not have is chosen again
  const known = (about: string) => about === NO_ITEM || view.items.some((i) => i.item_id === about);
  const ready = entries.every((e) => e.words.trim() && known(e.about));
  const many = entries.length > 1;
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        const questions = entries.map(({ words, about }) => ({ words, item_id: about === NO_ITEM ? null : about }));
        void run(() => write((api, v) => api.addQuestions(v, questions))).then((ok) => {
          if (!ok) return;
          setDraft("");
          saved();
          onDone?.();
          if (onOpened) onOpened();
          else goToStep(); // the form is gone, and the step is far above it
        });
      }}
    >
      {entries.map((entry, i) => (
        <div className="fp-val-form fp-val-copied" role={many ? "group" : undefined} aria-label={many ? `Question ${i + 1}` : undefined} key={i}>
          <div className="fp-val-field">
            <label htmlFor={`${id}-${i}`}>{many ? `Question ${i + 1}, as you got it` : "The question, as you got it"}</label>
            <textarea id={`${id}-${i}`} className="fp-val-input fp-val-area" rows={3} maxLength={MOST} value={entry.words} disabled={busy} onChange={(e) => put(i, { words: e.target.value })} />
          </div>
          <div className="fp-val-field">
            <label htmlFor={`${id}-${i}-about`}>What it is about</label>
            <select id={`${id}-${i}-about`} className="fp-val-input" value={known(entry.about) ? entry.about : ""} disabled={busy} onChange={(e) => put(i, { about: e.target.value })}>
              <option value="" disabled>Choose an item</option>
              <option value={NO_ITEM}>Not about one item</option>
              {view.items.map((item) => <option value={item.item_id} key={item.item_id}>{item.title}</option>)}
            </select>
          </div>
          {many && <button type="button" className="fp-text-btn fp-val-start" disabled={busy} onClick={() => setDraft(JSON.stringify(entries.filter((_, n) => n !== i)))}>Take question {i + 1} out</button>}
        </div>
      ))}
      <div className="fp-val-row fp-val-actions">
        <Go primary={false} busy={busy} busyLabel="Saving" disabled={!ready}>{onOpened ? "Open a new check on it" : many ? "Add these questions" : "Add this question"}</Go>
        {entries.length < AT_ONCE && <button type="button" className="fp-val-quiet" disabled={busy} onClick={() => setDraft(JSON.stringify([...entries, EMPTY]))}>{many ? "Add another question" : "They asked more than one"}</button>}
        {onDone && <button type="button" className="fp-text-btn" disabled={busy} onClick={() => { saved(); onDone(); }}>Cancel</button>}
        {!ready && <p className="fp-val-note">Paste the text and choose what it is about first.</p>}
      </div>
      <Outcome error={error} />
    </form>
  );
}

/** After a send: the way back in when Databricks asks for something. */
export function AskedPanel({ onOpened }: { onOpened(): void }) {
  const { view } = usePage();
  return (
    <Panel
      title="Databricks asked for something"
      note="Copy their question in here. A new check opens for you to answer it, with all that is here already. What you sent stays as it is, and your next package has the question and your answer."
    >
      <CopyIn onOpened={onOpened} />
      {view.cycle.repo && <p className="fp-val-note">If you changed {view.cycle.repo} for this, push that first.</p>}
    </Panel>
  );
}

function AnswerForm({ question, onDone }: { question: CopiedQuestion; onDone(saved: boolean): void }) {
  const { id: validation, write } = usePage();
  const [answer, setAnswer, saved] = useDraft(`${validation}:copied:${question.question_id}`, question.answer ?? "", { kind: "answer", question: question.question_id });
  const { busy, error, run } = useDoing();
  const id = useId();
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!answer.trim()) return;
        void run(() => write((api, v) => api.answerQuestion(v, question.question_id, answer))).then((ok) => {
          if (!ok) return;
          saved();
          onDone(true);
        });
      }}
    >
      <div className="fp-val-field">
        <label htmlFor={id}>Your answer to Databricks</label>
        <textarea id={id} className="fp-val-input fp-val-area" rows={4} maxLength={MOST} value={answer} aria-describedby={`${id}-note`} onChange={(e) => setAnswer(e.target.value)} />
        <p className="fp-val-note" id={`${id}-note`}>It goes into your package under the question. If a file shows it, add that first and say here where to look.</p>
      </div>
      <div className="fp-val-row fp-val-actions">
        <Go primary={false} busy={busy} busyLabel="Saving" disabled={!answer.trim()}>Save the answer</Go>
        <button type="button" className="fp-text-btn" disabled={busy} onClick={() => { saved(); onDone(false); }}>Cancel</button>
        {!answer.trim() && <p className="fp-val-note">Write a sentence or two first.</p>}
      </div>
      <Outcome error={error} />
    </form>
  );
}

function TakeOut({ question }: { question: CopiedQuestion }) {
  const { write } = usePage();
  const { busy, error, run } = useDoing();
  return (
    <>
      <ConfirmButton label="Remove this question" note="It will not be in your package." busy={busy} onConfirm={() => void run(() => write((api, v) => api.removeQuestion(v, question.question_id)))}>
        Remove this question
      </ConfirmButton>
      <Outcome error={error} />
    </>
  );
}

function Row({ question }: { question: CopiedQuestion }) {
  const { editable } = usePage();
  const [changing, setChanging] = useState(false);
  const [saved, setSaved] = useState(false);
  const row = useRef<HTMLLIElement>(null);
  // The form had the focus, and it is gone after the save: the row says what happened, and has it (#464)
  const took = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (saved && !changing && focusIsFree()) took.current?.focus();
  }, [saved, changing]);
  useArrive((l) => l.place?.kind === "answer" && l.place.question === question.question_id, (going) => {
    setChanging(true);
    going.done();
    focusField(() => row.current);
  });
  return (
    <li ref={row}>
      <p className="fp-val-ask-title">{question.title ?? "Not about one item"}</p>
      <Said by="copied">{nameText(question.words)}</Said>
      {question.answer !== null && !changing && <Said by="partner">{question.answer}</Said>}
      {question.answer === null && <p className="fp-val-note">Not answered yet.</p>}
      {changing && <AnswerForm question={question} onDone={(ok) => { setChanging(false); setSaved(ok); }} />}
      {saved && !changing && <p className="fp-val-took" role="status" tabIndex={-1} ref={took}>Saved. <OlderPackage /></p>}
      {editable && !changing && (
        <div className="fp-val-row">
          <button type="button" className="fp-val-quiet" onClick={() => setChanging(true)}>{question.answer === null ? "Answer it" : "Change the answer"}</button>
          <TakeOut question={question} />
        </div>
      )}
    </li>
  );
}

/** All of them, once a package was sent, with a way to add the next one while a check is open. */
export function CopiedPanel({ ref }: { ref?: Ref<HTMLElement> }) {
  const { view, editable } = usePage();
  const [adding, setAdding] = useState(false);
  const questions = view.questions ?? [];
  const form = useRef<HTMLDivElement>(null);
  useArrive((l) => l.place?.kind === "pasted", (going) => {
    setAdding(true);
    going.done();
    focusField(() => form.current);
  });
  if (view.last_sent_check === null || (questions.length === 0 && !editable)) return null;
  return (
    <Panel
      ref={ref}
      title="Questions you copied in"
      note={questions.length === 0 ? "If Databricks asks for something, copy it in here. PartyFact cannot see what they ask." : "From Databricks, as you got them. Your next package has each with your answer."}
      action={editable && !adding && <button type="button" className="fp-val-quiet" onClick={() => setAdding(true)}>Copy in a question</button>}
    >
      {adding && <div ref={form}><CopyIn onDone={() => setAdding(false)} /></div>}
      {questions.length > 0 && <ul className="fp-val-plain fp-val-copies">{questions.map((q) => <Row key={q.question_id} question={q} />)}</ul>}
    </Panel>
  );
}
