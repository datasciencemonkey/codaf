import { useId, useState } from "react";
import type { Fact } from "../api/validations";
import { usePage } from "./page";
import { Go, Outcome, Panel } from "./parts";
import { GROUP, itemsBehind, itemsLeft, questionsFor } from "./questions";
import { useDoing } from "./useValidation";
import { clock } from "./words";

type Answers = Record<string, boolean>;

function YesNo({ fact, value, because, onChange }: { fact: Fact; value: boolean | undefined; because?: string; onChange(value: boolean): void }) {
  const id = useId();
  return (
    <div className="fp-val-question" role="radiogroup" aria-labelledby={`${id}-q`}>
      <p id={`${id}-q`}>{fact.question}</p>
      {because && <p className="fp-val-note">{because}</p>}
      <div className="fp-val-yesno">
        {([true, false] as const).map((v) => (
          <label key={String(v)} data-on={value === v || undefined}>
            <input type="radio" name={id} checked={value === v} onChange={() => onChange(v)} />
            {v ? "Yes" : "No"}
          </label>
        ))}
      </div>
    </div>
  );
}

/** Saves the answers of one group. A no needs a reason, asked once for all of them. */
function Group({ facts, because, onSaved }: { facts: readonly Fact[]; because?: Readonly<Record<string, string>>; onSaved?(tookOff: number): void }) {
  const { view, write } = usePage();
  const [answers, setAnswers] = useState<Answers>(() => Object.fromEntries(facts.flatMap((f) => (f.value === null ? [] : [[f.fact_id, f.value]]))));
  const [reason, setReason] = useState(() => facts.find((f) => f.reason)?.reason ?? "");
  const { busy, error, run } = useDoing();
  const id = useId();
  const changed = facts.filter((f) => answers[f.fact_id] !== undefined && (answers[f.fact_id] !== f.value || (answers[f.fact_id] === false && reason.trim() !== f.reason)));
  const no = facts.some((f) => answers[f.fact_id] === false);
  const ready = changed.length > 0 && (!no || reason.trim() !== "");
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        const before = itemsLeft(view);
        let after = before;
        void run(async () => {
          for (const f of changed) after = itemsLeft(await write((api, v) => api.setFact(v, f.fact_id, answers[f.fact_id], answers[f.fact_id] ? undefined : reason.trim())));
        }).then((ok) => ok && onSaved?.(before - after));
      }}
    >
      <div className="fp-val-questions">
        {facts.map((f) => (
          <YesNo key={f.fact_id} fact={f} value={answers[f.fact_id]} because={because?.[f.fact_id]} onChange={(v) => setAnswers((a) => ({ ...a, [f.fact_id]: v }))} />
        ))}
      </div>
      {no && (
        <div className="fp-val-field">
          <label htmlFor={id}>Why not? One line, for the partner engineer</label>
          <input id={id} className="fp-val-input" value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
          {reason === "" && (
            <button type="button" className="fp-val-quiet fp-val-start" onClick={() => setReason("Our product does not do this.")}>Use “Our product does not do this.”</button>
          )}
        </div>
      )}
      <div className="fp-val-row fp-val-actions">
        <Go primary={false} busy={busy} busyLabel="Saving" disabled={!ready}>Save answers</Go>
        <p className="fp-val-note">Not sure about one? Leave it empty: its items stay on your list.</p>
      </div>
      <Outcome error={error} />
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
  const [took, setTook] = useState<number | null>(null);
  const waiting = ask.filter((f) => !later.includes(f.fact_id));
  const now = waiting.slice(0, GROUP);
  const most = new Set(now.flatMap((f) => itemsBehind(f.fact_id, view.items).map((i) => i.item_id))).size;
  if (view.facts.length === 0 || (!editable && answered.length === 0)) return null;
  return (
    <Panel
      title={now.length > 0 ? "Make your list shorter" : "Your answers"}
      note={
        !editable ? undefined
        : now.length > 0
          ? `Answering no here can take up to ${off(most)} off your list. ${waiting.length > now.length ? "There may be a few more after these." : "These are the last ones."}`
          : later.length > 0 ? "You skipped the rest, so their items stay on your list." : "Nothing more to ask."
      }
      action={
        now.length > 0 && editable ? (
          <button type="button" className="fp-text-btn" onClick={() => { setLater([...later, ...now.map((f) => f.fact_id)]); setTook(null); }}>Skip these</button>
        ) : later.length > 0 && editable ? (
          <button type="button" className="fp-val-quiet" onClick={() => setLater([])}>Ask me again</button>
        ) : undefined
      }
    >
      <p className="fp-val-took" role="status">{took === null ? "" : took > 0 ? `Saved. That took ${off(took)} off your list.` : "Saved."}</p>
      {editable && now.length > 0 && <Group key={now.map((f) => f.fact_id).join()} facts={now} onSaved={setTook} />}
      {editable && mentioned.length > 0 && (
        <details className="fp-val-fold">
          <summary>{mentioned.length} taken as yes from what you showed us</summary>
          <Group key={mentioned.map((m) => m.fact.fact_id).join()} facts={mentioned.map((m) => m.fact)} onSaved={setTook}
            because={Object.fromEntries(mentioned.map((m) => [m.fact.fact_id, `Taken as yes: “${m.word}” ${m.at === null ? "is in your description" : `at ${clock(m.at)} in your demo`}.`]))} />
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
  return (
    <div className="fp-val-answer">
      <div className="fp-val-row">
        <p>
          {fact.question} <strong>{fact.value ? "Yes" : "No"}</strong>
          {fact.reason && <span className="fp-val-note"> {fact.reason}</span>}
        </p>
        <button type="button" className="fp-text-btn" aria-expanded={open} aria-label={`Change: ${fact.question}`} onClick={() => setOpen(!open)}>{open ? "Close" : "Change"}</button>
      </div>
      {open && <Group facts={[fact]} onSaved={() => setOpen(false)} />}
    </div>
  );
}
