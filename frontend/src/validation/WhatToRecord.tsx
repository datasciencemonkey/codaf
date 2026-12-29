import { Fragment, useEffect, useRef, useState, type Ref } from "react";
import type { Fact } from "../api/validations";
import { usePage } from "./page";
import { Copy } from "./parts";
import { PartnerTypeForm } from "./PartnerType";
import { Group } from "./QuestionSet";
import { clipsInWords, EXPORT, maybe, ONLY_IF, onlyRecorded, planText, recordingPlan, recordingQuestions, surely, type Shot } from "./recording";
import { useKept } from "./useValidation";

/**
 * What to record, before the first upload (#449): a few questions that change it, then the plan.
 * Nothing here is needed to upload: the box for the recording is above it.
 */
export function WhatToRecord() {
  const { view } = usePage();
  // Choosing the type takes its form away: what comes in its place is next to read
  const chosen = useRef(false);
  // Another type is another list
  return view.track ? <ForType key={view.track} arrived={chosen.current} /> : <AnyType onChoosing={(on) => (chosen.current = on)} />;
}

/** The type is not chosen yet: what is true for all of them, and the way to a list of one's own. */
function AnyType({ onChoosing }: { onChoosing(on: boolean): void }) {
  const [choosing, setChoosing] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const cancelled = useRef(false);
  useEffect(() => {
    // Told after the page is drawn: a type that was confirmed has taken this away by then
    onChoosing(choosing);
    if (!choosing && cancelled.current) opener.current?.focus();
    cancelled.current = false;
  }, [choosing]);
  const choose = (on: boolean) => {
    cancelled.current = !on;
    setChoosing(on);
  };
  return (
    <div className="fp-val-plan">
      <h4 className="fp-val-plan-title">What to record</h4>
      <p className="fp-val-lede">The recording is what everything else is checked against. For every partner type:</p>
      <ol className="fp-val-shots">
        <li>Connect what you built to Databricks, from the first screen.</li>
        <li>Use it the way a customer would.</li>
        <li>Show the result in Databricks.</li>
      </ol>
      <p className="fp-val-note">Each type asks for more than this. Choose yours before you record, to avoid a second recording.</p>
      {choosing ? (
        <PartnerTypeForm primary={false} startHere onDone={() => choose(false)} />
      ) : (
        <button ref={opener} type="button" className="fp-val-quiet fp-val-start" onClick={() => choose(true)}>Choose your partner type</button>
      )}
    </div>
  );
}

function ForType({ arrived }: { arrived: boolean }) {
  const { id, view } = usePage();
  const [skipped, setSkipped] = useKept(`${id}:recording:${view.track}`, "");
  // Held from the first choice until all are saved: they are saved one by one, and each changes the list
  const [held, setHeld] = useState<readonly Fact[] | null>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const [done, setDone] = useState(arrived);
  const fresh = view.facts.every((f) => f.value === null);
  const ask = held ?? (fresh && !skipped ? recordingQuestions(view) : []);
  const asking = ask.length > 0;
  // What was pressed is gone: the questions, or the plan they made, are next to read
  useEffect(() => {
    if (done && document.activeElement === document.body) title.current?.focus();
  }, [done, asking]);
  const close = () => {
    setHeld(null);
    setDone(true);
  };
  if (!asking) return <Plan ref={title} />;
  const now = ask.map((f) => view.facts.find((x) => x.fact_id === f.fact_id) ?? f);
  return (
    <div className="fp-val-plan">
      <div className="fp-val-plan-head">
        <h4 className="fp-val-plan-title" tabIndex={-1} ref={title}>{ask.length === 1 ? "What to record: one question first" : `What to record: ${ask.length} questions first`}</h4>
        <button type="button" className="fp-text-btn" onClick={() => { setSkipped("yes"); close(); }}>Skip to the list</button>
      </div>
      <p className="fp-val-note">Your answers decide what the recording should show.</p>
      <Group key={ask.map((f) => f.fact_id).join()} facts={now} note="Not sure about one? Leave it empty." onTouch={() => setHeld(ask)} onSaved={close} />
    </div>
  );
}

function Shots({ shots }: { shots: readonly Shot[] }) {
  return (
    <ul>
      {shots.map(({ item, film }) => (
        <li key={item.item_id}>
          {film}
          {(!item.must_pass || onlyRecorded(item)) && <span className="fp-val-note">{!item.must_pass && "Good to have. "}{onlyRecorded(item) && "Only a recording can show this."}</span>}
        </li>
      ))}
    </ul>
  );
}

function Plan({ ref }: { ref?: Ref<HTMLHeadingElement> }) {
  const { view } = usePage();
  const plan = recordingPlan(view);
  const [sure, ifs] = [surely(plan.parts), maybe(plan.parts)];
  const elsewhere = plan.elsewhere.reduce((n, e) => n + e.titles.length, 0);
  return (
    <div className="fp-val-plan">
      <div className="fp-val-plan-head">
        <h4 className="fp-val-plan-title" tabIndex={-1} ref={ref}>What to record</h4>
        <Copy text={planText(plan, view)} label="Copy the list" />
      </div>
      {plan.whole && <p className="fp-val-lede">{plan.whole}</p>}
      {plan.parts.length > 0 && (
        <>
          <p className="fp-val-note">{clipsInWords(plan.parts, view.demo_left_s)} {EXPORT}</p>
          <ol className="fp-val-plan-parts">
            {sure.map((p) => (
              <li key={p.title}>
                <h5 className="fp-val-plan-part">{p.title}</h5>
                <div className="fp-val-plan-shots"><Shots shots={p.shots} /></div>
              </li>
            ))}
          </ol>
          {ifs.length > 0 && (
            <details className="fp-val-fold" open={sure.length === 0 || undefined}>
              <summary>{ONLY_IF} <span className="fp-count">{ifs.reduce((n, g) => n + g.shots.length, 0)}</span></summary>
              <p className="fp-val-note">Each depends on a question without an answer. You can answer them in the full checklist.</p>
              <div className="fp-val-plan-shots">
                {ifs.map((g) => <Fragment key={g.when}><p className="fp-val-plan-if">{g.when}:</p><Shots shots={g.shots} /></Fragment>)}
              </div>
            </details>
          )}
        </>
      )}
      {plan.words.length > 0 && (
        <p className="fp-val-note">Some of this is here because you wrote {plan.words.map((w) => `“${w}”`).join(", ")}. If that is wrong, correct it in the full checklist.</p>
      )}
      {plan.example && <p className="fp-val-note">A video cannot show everything. For example, “{plan.example.title}” is proven with {plan.example.how}. You do that after the upload.</p>}
      {elsewhere > 0 && (
        <details className="fp-val-fold">
          <summary>{elsewhere} {elsewhere === 1 ? "thing" : "things"} a video cannot show</summary>
          <dl className="fp-val-facts">
            {plan.elsewhere.map((e) => (
              <Fragment key={e.how}>
                <dt>With {e.how}</dt>
                <dd>{e.titles.map((t) => <span key={t}>{t}</span>)}</dd>
              </Fragment>
            ))}
          </dl>
          {plan.elsewhereOpen && <p className="fp-val-note">There can be more, depending on the questions without an answer.</p>}
        </details>
      )}
    </div>
  );
}

/** Once a demo is there: the plan folded away, for the clips that are still to come. */
export function RecordMore() {
  const { view, editable } = usePage();
  const plan = recordingPlan(view);
  if (!editable || !view.track || plan.parts.length === 0 || view.files.every((f) => f.kind !== "demo" || f.state === "removed")) return null;
  return (
    <details className="fp-val-fold fp-val-more">
      <summary>What to record in another clip</summary>
      <p className="fp-val-note">What your files show leaves this list once they are compared with the checklist.</p>
      <Plan />
    </details>
  );
}
