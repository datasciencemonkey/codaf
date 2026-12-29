import { useId, useState, type Ref } from "react";
import type { ChecklistItem } from "../api/validations";
import { checklistGroups, type ItemGroup } from "./checklistModel";
import { EvidenceList, ItemStatusLine, needs, standing, Ways } from "./Item";
import { usePage } from "./page";
import { Mark, Panel, Score } from "./parts";
import { answerFirst, openQuestions, questionsFor } from "./questions";
import { ItemQuestion } from "./QuestionSet";
import { useArrive } from "./unsaved";
import { WayOut } from "./WayOut";

function ItemRow({ item }: { item: ChecklistItem }) {
  const { editable, view } = usePage();
  const [open, setOpen] = useState(false);
  useArrive((l, inStep) => !inStep && l.place?.kind === "item" && l.place.item === item.item_id, () => setOpen(true));
  const id = useId();
  const reasons = item.status === "not_applicable" ? view.facts.filter((f) => item.applies_when.includes(f.fact_id) && f.value === false) : [];
  const { word, mark } = standing(item, view.facts);
  const [question] = openQuestions(item, view.facts);
  // Whether it applies comes before how to clear it
  const first = editable && answerFirst(item, view.facts);
  return (
    <li className="fp-val-check" data-open={open || undefined}>
      <button type="button" className="fp-val-check-head" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        <Mark kind={mark} />
        <span className="fp-val-check-title">
          {item.title}
          <span className="fp-visually-hidden">. {word}</span>
        </span>
        {item.must_pass && <span className="fp-val-must">Must have</span>}
        <svg className="fp-chevron fp-val-chevron" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
          <path d="M3.5 2 6.5 5 3.5 8" fill="none" stroke="currentColor" strokeWidth="1.25" />
        </svg>
      </button>
      {!open && editable && !first && !["verified", "not_applicable", "databricks"].includes(item.status) && <p className="fp-val-check-ask">{item.ask}</p>}
      <div id={id} hidden={!open}>
        {open && (
          <div className="fp-val-check-body">
            <ItemStatusLine item={item} />
            <p>{item.why}</p>
            {question && editable && item.status !== "verified" && <ItemQuestion key={question.fact_id} fact={question} item={item} />}
            {question && !editable && <p className="fp-val-note">{question.question} This had no answer, so it counted as a yes.</p>}
            {editable && !first && item.status !== "verified" && item.status !== "not_applicable" && <p className="fp-val-lede">{item.ask}</p>}
            {editable && !first && needs(item) && <p className="fp-val-note">{needs(item)}</p>}
            {reasons.map((f) => <p className="fp-val-note" key={f.fact_id}>{f.question} You said no: {f.reason}</p>)}
            <EvidenceList item={item} />
            {editable && !first && <WayOut item={item} primary={false} />}
            {editable && !first && <Ways item={item} primary={false} startOpen={false} />}
            <a className="fp-link" href={item.source_url} target="_blank" rel="noreferrer">Read the requirement<span className="fp-visually-hidden"> (opens in a new tab)</span></a>
          </div>
        )}
      </div>
    </li>
  );
}

function Group({ group }: { group: ItemGroup }) {
  const [more, setMore] = useState(false);
  useArrive((l, inStep) => !inStep && l.place?.kind === "item" && group.items.slice(group.first).some((i) => l.place?.kind === "item" && i.item_id === l.place.item), () => setMore(true));
  const folded = group.first === 0;
  const shown = more ? group.items : group.items.slice(0, group.first);
  const rest = group.items.length - shown.length;
  const id = useId();
  const word = folded ? (more ? "Hide" : "Show") : more ? "Show fewer" : `Show ${rest} more`;
  const toggle = (
    <button type="button" className="fp-text-btn fp-val-start" aria-expanded={more} aria-label={`${word}: ${group.title}`} onClick={() => setMore(!more)}>
      {word}
    </button>
  );
  return (
    <section className="fp-val-group" aria-labelledby={id} data-group={group.id} data-folded={folded || undefined}>
      <div className="fp-val-group-head">
        <h4 className="fp-val-group-title" id={id}>
          {group.title} <span className="fp-count">{group.items.length}</span>
        </h4>
        {folded && toggle}
      </div>
      {(!folded || more) && <p className="fp-val-note">{group.note}</p>}
      {shown.length > 0 && <ul className="fp-val-checks">{shown.map((i) => <ItemRow key={i.item_id} item={i} />)}</ul>}
      {!folded && (rest > 0 || more) && toggle}
    </section>
  );
}

/** The checklist: what needs attention first, three at a time, the rest folded with a count. */
export function ChecklistPanel({ ref }: { ref?: Ref<HTMLElement> }) {
  const { view, editable } = usePage();
  if (view.items.length === 0) {
    return <Panel title="Your checklist" note="It opens once your partner type is confirmed. It is chosen for your type, and only what applies to your product is on it." />;
  }
  return (
    <Panel ref={ref} title="Your checklist" note={`${view.items_verified} of ${view.items_total} items have the evidence they need.`} action={view.cycle.checklist_status === "draft" && <span className="fp-tag">Draft checklist</span>}>
      <Score score={view.score} />
      {checklistGroups(view.items, { current: view.next_step.item_id, sent: !editable, doubtful: questionsFor(view).ask.map((f) => f.fact_id), unanswered: view.facts.filter((f) => f.value === null).map((f) => f.fact_id) }).map((g) => <Group key={g.id} group={g} />)}
    </Panel>
  );
}
