import { Fragment } from "react";
import { usePage } from "./page";
import { Copy } from "./parts";
import { clipsInWords, EXPORT, LATER, maybe, ONLY_IF, onlyRecorded, planText, recordingPlan, surely, type Shot } from "./recording";

/** What to record, before the first upload (#449). Nothing here is needed to upload: the box for the recording is above it. */
export function WhatToRecord({ onCard }: { onCard(): void }) {
  const { view } = usePage();
  if (view.track) return <Plan onCard={onCard} />;
  // Only one that was described before the card was there: what is true for all types, and the way to a list of its own
  return (
    <div className="fp-val-plan">
      <h4 className="fp-val-plan-title">What to record</h4>
      <p className="fp-val-lede">The recording is what everything else is checked against. For every partner type:</p>
      <ol className="fp-val-shots">
        <li>Connect what you built to Databricks, from the first screen.</li>
        <li>Use it the way a customer would.</li>
        <li>Show the result in Databricks.</li>
      </ol>
      <p className="fp-val-note">Choose your type before you record, and you get a list for it.</p>
      <button type="button" className="fp-val-quiet fp-val-start" onClick={onCard}>Choose your partner type</button>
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

function Plan({ onCard }: { onCard(): void }) {
  const { view, editable } = usePage();
  const plan = recordingPlan(view);
  const [sure, ifs] = [surely(plan.parts), maybe(plan.parts)];
  const elsewhere = plan.elsewhere.reduce((n, e) => n + e.titles.length, 0);
  return (
    <div className="fp-val-plan">
      <div className="fp-val-plan-head">
        <h4 className="fp-val-plan-title">What to record</h4>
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
              <div className="fp-val-plan-shots">
                {ifs.map((g) => <Fragment key={g.when}><p className="fp-val-plan-if">{g.when}:</p><Shots shots={g.shots} /></Fragment>)}
              </div>
            </details>
          )}
        </>
      )}
      {editable && view.facts.some((f) => f.value === null) && (
        <div className="fp-val-row">
          <p className="fp-val-note">
            {plan.words.length > 0
              ? `Some of this is here because you wrote ${plan.words.map((w) => `“${w}”`).join(", ")}. The rest depends on what your product does.`
              : "Some of this depends on what your product does."}
          </p>
          <button type="button" className="fp-val-quiet" onClick={onCard}>Say what it does</button>
        </div>
      )}
      {elsewhere > 0 && (
        <details className="fp-val-fold">
          <summary>{elsewhere} {elsewhere === 1 ? "thing" : "things"} a video cannot show</summary>
          <p className="fp-val-note">{LATER}</p>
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
export function RecordMore({ onCard }: { onCard(): void }) {
  const { view, editable } = usePage();
  const plan = recordingPlan(view);
  if (!editable || !view.track || plan.parts.length === 0 || view.files.every((f) => f.kind !== "demo" || f.state === "removed")) return null;
  return (
    <details className="fp-val-fold fp-val-more">
      <summary>What to record in another clip</summary>
      <p className="fp-val-note">What your files show leaves this list once they are compared with the checklist.</p>
      <Plan onCard={onCard} />
    </details>
  );
}
