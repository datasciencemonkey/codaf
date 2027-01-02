import { useEffect, useRef, useState } from "react";
import type { NextStep, PackageView } from "../api/validations";
import type { ApiError } from "../api/views";
import { HandOver } from "./HandOver";
import { InterviewCard } from "./InterviewCard";
import { CheckAgain } from "./Item";
import { usePage } from "./page";
import { Go, Mark, Outcome } from "./parts";
import { PackageDesk } from "./PackageDesk";
import { WhatToRecord } from "./PlanView";
import { SeenNote } from "./Points";
import { UploadBox } from "./UploadBox";
import { AskAdmin, ComparisonBar } from "./Waits";
import { atAbout, comparisonPaused, SIGNED_OUT, stepRetriesAt, waitsOf } from "./waits";
import { focusIsFree } from "./StepCard";
import { refusedWords, SENT, TURN } from "./words";

/** How the server says how far the comparison is. */
const COUNT = / \d+ of \d+ items? done\./;

/** The steps that are about one package. */
const PACKAGE: readonly NextStep["code"][] = ["review_package", "send_package"];

/**
 * The one thing to do now, done right here (#379). The server says what it is, in its own words;
 * this gives it the one action. It is the page's only box and holds its only Lava fill.
 */
export function NextStepDesk({ full, onFull, onShowMore, onCard }: { full: boolean; onFull(): void; onShowMore(): void; onCard(): void }) {
  const { view, stepWords } = usePage();
  const step = view.next_step;
  const desk = useRef<HTMLElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  // Finishing a step takes the control that had focus with it: the new step gets it, in view. A control
  // that is still there keeps it: after an approval, a send can have begun before the step is read
  const acted = useRef(false);
  const key = step.code;
  const last = useRef(key);
  useEffect(() => {
    if (last.current === key) return;
    last.current = key;
    if (acted.current && focusIsFree()) {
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
  const [who, text] = sent ? (["you", SENT] as const) : [step.who, stepWords ?? step.text];
  const mine = who === "you";
  // What could still be done before the review is smaller: Approve has to stay near on a phone (#512)
  const [, first, more] = (step.code === "review_package" && /^(.*?then approve [^.]*\.) (.+)$/.exec(text)) || [null, text, null];
  // Read out when the step changes, not at every item that is counted: the bar has the count
  const refused = refusedWords(step);
  const said = [text.replace(COUNT, ""), refused].filter(Boolean).join(" ");
  return (
    <section className="fp-val-desk" ref={desk} aria-labelledby="val-next" data-who={who} onClickCapture={() => (acted.current = true)} onKeyDownCapture={() => (acted.current = true)}>
      <p className="fp-val-desk-who">
        <Mark kind={mine ? "waiting" : who === "app" ? "working" : "shipped"} />
        {TURN[who]}
      </p>
      <h3 className="fp-val-desk-title" id="val-next" tabIndex={-1} ref={title}>
        {first}
        {more && <span className="fp-val-desk-more"> {more}</span>}
      </h3>
      <p className="fp-visually-hidden" role="status">{said}</p>
      {refused && <p className="fp-val-error">{refused}</p>}
      <SeenNote />
      {/* Approving and sending are about one package: what was on screen stays there between them */}
      <Task key={packing ? `package:${view.cycle_number}` : key} step={step} full={full} onFull={onFull} onShowMore={onShowMore} onCard={onCard} sent={sent} onSent={setOut} onLate={(error) => setLate({ check: view.cycle_number, error })} />
      {late?.check === view.cycle_number && <Outcome error={late.error} />}
    </section>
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
      {/* Paused, the server's words say it already */}
      <p className="fp-val-lede">{!paused && `${comparison ? "This is the longest step. " : ""}You don't need to do anything for it. `}This page updates by itself. You can leave it and come back.</p>
    </>
  );
}

interface TaskProps {
  step: NextStep;
  /** The full checklist is open, and the way to it. */
  full: boolean;
  onFull(): void;
  onShowMore(): void;
  /** To the card, with its fields open. */
  onCard(): void;
  sent: PackageView | null;
  onSent(sent: PackageView): void;
  onLate(error: ApiError): void;
}

function Task({ step, full, onFull, onShowMore, onCard, sent, onSent, onLate }: TaskProps) {
  const { view, settings } = usePage();
  switch (step.code) {
    case "describe_expectations":
    case "confirm_track":
      return <InterviewCard primary />;
    case "upload_demo":
      return (
        <>
          {/* First, for whoever has a recording already. What to record is right below it */}
          <UploadBox kind="demo" primary />
          {/* One thing at a time: before the first upload ever, its two volumes come first */}
          {settings?.ready !== false && <WhatToRecord full={full} onFull={onFull} onCard={onCard} />}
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
      return <Waiting />;
    case "check_again":
      return (
        <AskAndCheck />
      );
    case "review_package":
    case "send_package":
      return (
        <>
          {sent && <HandOver sha256={sent.package_sha256} />}
          <PackageDesk sent={sent} onShowMore={onShowMore} onCard={onCard} onSent={onSent} onLate={onLate} />
        </>
      );
    case "wait_for_databricks":
      return <HandOver sha256={view.package_sha256} />;
    default:
      return null; // the contract still names steps about single items and moments, and no server has them any more (#567)
  }
}
