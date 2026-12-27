import { useEffect, useRef } from "react";
import type { NextStep } from "../api/validations";
import { DescribeForm } from "./Describe";
import { CheckAgain, EvidenceList, ItemStatusLine, needs, Ways } from "./Item";
import { usePage } from "./page";
import { Go, Mark } from "./parts";
import { PackageDesk } from "./PackageDesk";
import { PartnerTypeForm } from "./PartnerType";
import { PointReview } from "./Points";
import { UploadBox } from "./UploadBox";

/**
 * The one thing to do now, done right here (#379). The server says what it is, in its own words;
 * this gives it the one action. It is the page's only box and holds its only Lava fill.
 */
export function NextStepDesk({ onShowAnswers }: { onShowAnswers(): void }) {
  const { view } = usePage();
  const step = view.next_step;
  const desk = useRef<HTMLElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  // Finishing a step takes the control that had focus with it: the new step gets it, in view
  const acted = useRef(false);
  const key = `${step.code}:${step.item_id ?? ""}`;
  const last = useRef(key);
  useEffect(() => {
    if (last.current === key) return;
    last.current = key;
    if (acted.current && (document.activeElement === document.body || desk.current?.contains(document.activeElement))) {
      title.current?.focus({ preventScroll: true });
      desk.current?.scrollIntoView?.({ block: "nearest" });
    }
    acted.current = false;
  }, [key]);
  const mine = step.who === "you";
  return (
    <section className="fp-val-desk" ref={desk} aria-labelledby="val-next" data-who={step.who} onClickCapture={() => (acted.current = true)} onKeyDownCapture={() => (acted.current = true)}>
      <p className="fp-val-desk-who">
        <Mark kind={mine ? "waiting" : step.who === "app" ? "working" : "shipped"} />
        {mine ? "Your next step" : step.who === "app" ? "PartyFact is working" : "With Databricks now"}
      </p>
      <h3 className="fp-val-desk-title" id="val-next" tabIndex={-1} ref={title}>
        {step.text}
      </h3>
      <p className="fp-visually-hidden" role="status">{step.text}</p>
      {/* Approving and sending are about one package: what was on screen stays there between them */}
      <Task key={["review_package", "send_package"].includes(step.code) ? "package" : key} step={step} onShowAnswers={onShowAnswers} />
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

function Task({ step, onShowAnswers }: { step: NextStep; onShowAnswers(): void }) {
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
      return <p className="fp-val-lede">This page updates by itself. You can leave it and come back.</p>;
    case "confirm_points":
      return <PointReview />;
    case "confirm_track":
      return <PartnerTypeForm primary />;
    case "fix_item":
    case "prove_item":
      if (!item) return null;
      return (
        <>
          <p className="fp-val-lede">{item.ask}</p>
          <p className="fp-val-note">{item.why}</p>
          <ItemStatusLine item={item} must />
          <EvidenceList item={item} />
          {needs(item) && <p className="fp-val-note">{needs(item)}</p>}
          <Ways item={item} primary startOpen />
        </>
      );
    case "check_again":
      return <CheckAgain primary />;
    case "review_facts":
      return (
        <div className="fp-val-row fp-val-actions">
          <Go type="button" primary onClick={onShowAnswers}>Go over my answers</Go>
        </div>
      );
    case "review_package":
    case "send_package":
      return <PackageDesk />;
    case "wait_for_databricks":
      return <p className="fp-val-lede">Nothing more to do for now. What you sent stays here to read.</p>;
  }
}
