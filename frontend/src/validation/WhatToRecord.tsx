import { Fragment, useEffect, useRef, useState, type Ref } from "react";
import type { ChecklistItem, Fact } from "../api/validations";
import { usePage } from "./page";
import { Copy } from "./parts";
import { PartnerTypeForm } from "./PartnerType";
import { Group } from "./QuestionSet";
import { clipsInWords, onlyRecorded, planText, recordingPlan, recordingQuestions } from "./recording";
import { useDraft } from "./useValidation";
import { either } from "./words";

/**
 * What to record, before the first upload (#449): a few questions that change it, then the plan.
 * Nothing here is needed to upload: the box for the recording is always below.
 * Mount it with the partner type as its `key`: another type is another list.
 */
export function WhatToRecord() {
  const { view } = usePage();
  return view.track ? <ForType /> : <AnyType />;
}

/** The type is not chosen yet: what is true for all of them, and the way to a list of one's own. */
function AnyType() {
  const [choosing, setChoosing] = useState(false);
  return (
    <>
      <p className="fp-val-lede">This is what everything else is checked against. A few minutes is enough:</p>
      <ol className="fp-val-shots">
        <li>Connect your product to Databricks, from the first screen.</li>
        <li>Use it the way a customer would.</li>
        <li>Show the result in Databricks.</li>
      </ol>
      {choosing ? (
        <PartnerTypeForm primary={false} onDone={() => setChoosing(false)} />
      ) : (
        <div className="fp-val-row">
          <button type="button" className="fp-val-quiet" onClick={() => setChoosing(true)}>Choose your partner type</button>
          <p className="fp-val-note">Then you see what to record for it.</p>
        </div>
      )}
    </>
  );
}

function ForType() {
  const { id, view } = usePage();
  const [skipped, setSkipped] = useDraft(`${id}:recording:${view.track}`, "");
  // Held from the first choice until all are saved: they are saved one by one, and each changes the list
  const [held, setHeld] = useState<readonly Fact[] | null>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const [done, setDone] = useState(false);
  const fresh = view.facts.every((f) => f.value === null);
  const ask = held ?? (fresh && !skipped ? recordingQuestions(view) : []);
  const asking = ask.length > 0;
  // The button that was pressed is gone: the plan it made is next to read
  useEffect(() => {
    if (done && !asking && document.activeElement === document.body) title.current?.focus();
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
        <h4 className="fp-val-plan-title">{ask.length === 1 ? "One question first" : `${ask.length} questions first`}</h4>
        <button type="button" className="fp-text-btn" onClick={() => { setSkipped("yes"); close(); }}>Skip to what to record</button>
      </div>
      <p className="fp-val-note">Your answers decide what the recording should show.</p>
      <Group key={ask.map((f) => f.fact_id).join()} facts={now} note="Not sure about one? Leave it empty." onTouch={() => setHeld(ask)} onSaved={close} />
    </div>
  );
}

function Shots({ items }: { items: readonly ChecklistItem[] }) {
  return (
    <ul className="fp-val-plan-shots">
      {items.map((i) => (
        <li key={i.item_id}>
          {i.ask}
          {(!i.must_pass || onlyRecorded(i)) && <span className="fp-val-note">{!i.must_pass && `${i.title}. Good to have. `}{onlyRecorded(i) && "Only a recording can show this."}</span>}
        </li>
      ))}
    </ul>
  );
}

function Plan({ ref }: { ref?: Ref<HTMLHeadingElement> }) {
  const { view } = usePage();
  const plan = recordingPlan(view);
  const maybe = plan.maybe.reduce((n, m) => n + m.items.length, 0);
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
          <p className="fp-val-note">{clipsInWords(plan.parts.length, view.demo_left_s)}</p>
          <ol className="fp-val-plan-parts">
            {plan.parts.map((p) => (
              <li key={p.title}>
                <h5 className="fp-val-plan-part">{p.title}</h5>
                <Shots items={p.items} />
              </li>
            ))}
          </ol>
        </>
      )}
      {plan.words.length > 0 && (
        <p className="fp-val-note">Some of this is here because you wrote {either(plan.words.map((w) => `“${w}”`)).replace(/ or (?=“[^“]*$)/, " and ")}. If that is wrong, correct it under Prove.</p>
      )}
      {maybe > 0 && (
        <details className="fp-val-fold">
          <summary>{maybe} more, only if {maybe === 1 ? "it fits" : "they fit"} your product</summary>
          <div className="fp-val-plan-maybe">
            <p className="fp-val-note">Where your answer is yes, record what is under it too. You can answer these under Prove.</p>
            {plan.maybe.map((m) => (
              <div key={m.question}>
                <p className="fp-val-note">{m.question}</p>
                <Shots items={m.items} />
              </div>
            ))}
          </div>
        </details>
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
