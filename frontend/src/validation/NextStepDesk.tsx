import { useEffect, useRef, useState } from "react";
import type { NextStep, PackageView } from "../api/validations";
import type { ApiError } from "../api/views";
import { AnswerCopied } from "./Copied";
import { DescribeForm } from "./Describe";
import { HandOver } from "./HandOver";
import { CheckAgain, EvidenceList, ItemStatusLine, needs, Ways } from "./Item";
import { usePage } from "./page";
import { Go, Mark, Outcome } from "./parts";
import { PackageDesk } from "./PackageDesk";
import { PartnerTypeForm } from "./PartnerType";
import { PointReview } from "./Points";
import { ItemQuestion } from "./QuestionSet";
import { UploadBox } from "./UploadBox";
import { AskAdmin, ComparisonBar } from "./Waits";
import { asksToCheck, atAbout, comparisonPaused, SIGNED_OUT, stepRetriesAt, waitsOf } from "./waits";
import { againstOf, WayOut } from "./WayOut";
import { SENT, TURN } from "./words";

/** How the server says how far the comparison is. */
const COUNT = / \d+ of \d+ items? done\./;

/** The steps that are about one package. */
const PACKAGE: readonly NextStep["code"][] = ["review_package", "send_package"];

/**
 * The one thing to do now, done right here (#379). The server says what it is, in its own words;
 * this gives it the one action. It is the page's only box and holds its only Lava fill.
 */
export function NextStepDesk({ onShowAnswers, onShowMore }: { onShowAnswers(): void; onShowMore(): void }) {
  const { view } = usePage();
  const step = view.next_step;
  const desk = useRef<HTMLElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  // Finishing a step takes the control that had focus with it: the new step gets it, in view. A control
  // that is still there keeps it: after an approval, a send can have begun before the step is read
  const acted = useRef(false);
  const key = `${step.code}:${step.item_id ?? ""}:${step.fact_id ?? ""}:${step.question_id ?? ""}`;
  const last = useRef(key);
  useEffect(() => {
    if (last.current === key) return;
    last.current = key;
    if (acted.current && document.activeElement === document.body) {
      title.current?.focus({ preventScroll: true });
      desk.current?.scrollIntoView?.({ block: "nearest" });
    }
    acted.current = false;
  }, [key]);
  // A package that went out is out, even if the validation could not be read again since. It says
  // so for its own check only: a new check on this page has a package that did not go anywhere
  const [out, setOut] = useState<PackageView | null>(null);
  // Another package of this check went out first: said here, because the desk below is gone by then
  const [late, setLate] = useState<{ check: number; error: ApiError } | null>(null);
  const packing = PACKAGE.includes(step.code);
  const sent = packing && out?.manifest.cycle_number === view.cycle_number ? out : null;
  const [who, text] = sent ? (["you", SENT] as const) : [step.who, step.text];
  const mine = who === "you";
  // Read out when the step changes, not at every item that is counted: the bar has the count
  const said = text.replace(COUNT, "");
  return (
    <section className="fp-val-desk" ref={desk} aria-labelledby="val-next" data-who={who} onClickCapture={() => (acted.current = true)} onKeyDownCapture={() => (acted.current = true)}>
      <p className="fp-val-desk-who">
        <Mark kind={mine ? "waiting" : who === "app" ? "working" : "shipped"} />
        {TURN[who]}
      </p>
      <h3 className="fp-val-desk-title" id="val-next" tabIndex={-1} ref={title}>
        {text}
      </h3>
      <p className="fp-visually-hidden" role="status">{said}</p>
      {/* Approving and sending are about one package: what was on screen stays there between them */}
      <Task key={packing ? `package:${view.cycle_number}` : key} step={step} onShowAnswers={onShowAnswers} onShowMore={onShowMore} sent={sent} onSent={setOut} onLate={(error) => setLate({ check: view.cycle_number, error })} />
      {late?.check === view.cycle_number && <Outcome error={late.error} />}
    </section>
  );
}

/** What to record, in the order to record it. */
function Shots() {
  return (
    <>
      <p className="fp-val-lede">This is what everything else is checked against. A few minutes is enough:</p>
      <ol className="fp-val-shots">
        <li>Connect your product to Databricks, from the first screen.</li>
        <li>Use it the way a customer would.</li>
        <li>Show the result in Databricks.</li>
      </ol>
    </>
  );
}

/** What to ask an admin for, if anything, and the one button. */
function AskAndCheck() {
  const { view } = usePage();
  return (
    <>
      <AskAdmin needs={[...new Set([...waitsOf(view, "show").needs, ...waitsOf(view, "prove").needs])]} />
      <CheckAgain primary />
    </>
  );
}

function Waiting() {
  const { view } = usePage();
  const at = stepRetriesAt(view);
  const comparison = view.next_step.code === "wait_for_checks" ? view.comparison : null;
  const paused = at !== null || comparisonPaused(view);
  return (
    <>
      {comparison && <ComparisonBar comparison={comparison} paused={paused} />}
      {at && <p className="fp-val-lede">The next try is {atAbout(at)}.{comparison && !COUNT.test(view.next_step.text) && ` ${comparison.items_compared} of ${comparison.items_to_compare} items are done.`}</p>}
      <p className="fp-val-lede">{comparison && !paused && "This is the longest step. "}This page updates by itself. You can leave it and come back.</p>
    </>
  );
}

interface TaskProps {
  step: NextStep;
  onShowAnswers(): void;
  onShowMore(): void;
  sent: PackageView | null;
  onSent(sent: PackageView): void;
  onLate(error: ApiError): void;
}

function Task({ step, onShowAnswers, onShowMore, sent, onSent, onLate }: TaskProps) {
  const { view, settings } = usePage();
  const item = view.items.find((i) => i.item_id === step.item_id);
  switch (step.code) {
    case "describe_expectations":
      return <DescribeForm primary />;
    case "upload_demo":
      return (
        <>
          {/* One thing at a time: before the first upload ever, its two volumes come first */}
          {settings?.ready !== false && <Shots />}
          <UploadBox kind="demo" primary />
        </>
      );
    case "upload_diagram":
      return (
        <>
          <p className="fp-val-lede">One picture: your product, Databricks, how it signs in, and what passes between them.</p>
          <UploadBox kind="diagram" primary />
        </>
      );
    case "wait_for_files":
    case "wait_for_demo":
    case "wait_for_checks":
      // Paused until the owner is signed in again
      if (step.who === "you" || step.text.includes(SIGNED_OUT)) {
        return (
          <div className="fp-val-row fp-val-actions">
            <Go type="button" primary onClick={() => window.location.reload()}>Reload the page</Go>
          </div>
        );
      }
      return (
        <>
          <Waiting />
          {asksToCheck(view) && <AskAndCheck />}
        </>
      );
    case "confirm_points":
      return <PointReview />;
    case "confirm_track":
      return <PartnerTypeForm primary />;
    case "fix_item":
    case "prove_item": {
      if (!item) return null;
      const { main } = againstOf(view, item);
      const other = main === "remove" || main === "code"; // what clears it is no upload
      return (
        <>
          {!other && <p className="fp-val-lede">{item.ask}</p>}
          <p className="fp-val-note">{item.why}</p>
          <ItemStatusLine item={item} must />
          <EvidenceList item={item} />
          {needs(item) && <p className="fp-val-note">{needs(item)}</p>}
          <WayOut item={item} primary />
          <Ways key={String(other)} item={item} primary={!other} startOpen={!other} />
        </>
      );
    }
    case "answer_question": {
      const fact = view.facts.find((f) => f.fact_id === step.fact_id);
      if (!item || !fact) return null;
      return (
        <>
          <ItemQuestion fact={fact} item={item} primary />
          <EvidenceList item={item} />
        </>
      );
    }
    case "answer_databricks": {
      const question = view.questions?.find((q) => q.question_id === step.question_id);
      return question ? <AnswerCopied question={question} /> : null;
    }
    case "check_again":
      return (
        <>
          {/* The step can say that one may still send, and no package is here before this check is over */}
          {view.stage === "review" && view.check_note === null && <p className="fp-val-lede">Your package comes after this check, unless it finds something to fix.</p>}
          <AskAndCheck />
        </>
      );
    case "review_facts":
      return (
        <div className="fp-val-row fp-val-actions">
          <Go type="button" primary onClick={onShowAnswers}>Go over my answers</Go>
        </div>
      );
    case "review_package":
    case "send_package":
      return (
        <>
          {sent && <HandOver path={sent.package_path} />}
          <PackageDesk sent={sent} onShowMore={onShowMore} onSent={onSent} onLate={onLate} />
        </>
      );
    case "wait_for_databricks":
      return <HandOver path={view.package_path} />;
  }
}
