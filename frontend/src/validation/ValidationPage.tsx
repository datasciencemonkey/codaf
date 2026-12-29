import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { ValidationStage } from "../api/validations";
import { ChecklistPanel } from "./Checklist";
import { AskedPanel, CopiedPanel } from "./Copied";
import { DescribePanel } from "./Describe";
import { FilesPanel } from "./Files";
import { NextStepDesk } from "./NextStepDesk";
import { PageContext, usePage, type Page } from "./page";
import { Copy, Outcome, Panel, StageTrack } from "./parts";
import { CodePanel } from "./NewCheck";
import { SentPanel } from "./PackageDesk";
import { Stops } from "./PackageContents";
import { PartnerTypePanel } from "./PartnerType";
import { DemoPanel, TakeBack } from "./Points";
import { QuestionsPanel } from "./QuestionSet";
import { ReviewedAgainst } from "./ReviewedAgainst";
import { focusIsFree, goToStep, useStepCard } from "./StepCard";
import { ChecksPanel } from "./Waits";
import { RecordMore } from "./WhatToRecord";
import { forgetChoices, GoingTo, useHolds, useLeft, type Left } from "./unsaved";
import { UnsavedLine } from "./UnsavedLine";
import { useDoing, useSettings, useValidation } from "./useValidation";
import { ALERT, nameText, typeName } from "./words";

/** One validation, `#validations/<id>` (#379): where it stands, the one next step, and its stage. */
export function ValidationPage({ id, href, listHref, onCard }: { id: string; href: string; listHref: string; onCard(card: ReactNode): void }) {
  const { view, error, read, write, live } = useValidation(id);
  useStepCard(view, href, onCard);
  const settings = useSettings();
  const [atOnce, setAtOnce] = useState<readonly string[]>([]);
  const page = useMemo<Page | null>(
    () => view && { id, view, write, read, atOnce, setAtOnce, editable: view.cycle.is_open, settings: settings.view, settingsError: settings.error, readSettings: settings.read, onSettings: settings.put },
    [id, view, write, read, atOnce, settings.view, settings.error, settings.read, settings.put]
  );
  const back = (
    <a className="fp-val-back" href={listHref}>
      <svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false"><path d="M6.5 2 3.5 5l3 3" fill="none" stroke="currentColor" strokeWidth="1.25" /></svg>
      All validations
    </a>
  );
  if (!page) {
    return (
      <main className="fp-val-page" aria-busy={!error} aria-label="Validation" data-testid="validation-page">
        <div className="fp-val-col">
          {back}
          {!error && <p className="fp-val-note">Reading this validation…</p>}
          {error && (
            <div className="fp-val-desk">
              <h2 className="fp-val-desk-title">{error.status === 404 ? "This validation is not here." : "This validation could not be read."}</h2>
              <p className="fp-val-error" role="alert">{error.message}</p>
              {error.status !== 404 && <button type="button" className="fp-val-quiet fp-val-start" onClick={read}>Try again</button>}
            </div>
          )}
        </div>
      </main>
    );
  }
  return (
    <PageContext.Provider value={page}>
      <main className="fp-val-page" aria-labelledby="val-name" data-testid="validation-page">
        <div className="fp-val-col">
          {back}
          {(error || !live) && (
            <p className="fp-toast fp-val-toast" data-tone={error ? "err" : "warn"} role="status">
              <span>{error ? `${error.message} This is what we last read.` : "This page may be out of date."}</span>
              <button type="button" className="fp-text-btn" onClick={read}>Read it again</button>
            </p>
          )}
          <Body />
        </div>
      </main>
    </PageContext.Provider>
  );
}

function Alerts() {
  const { view, write } = usePage();
  const { busy, error, run } = useDoing();
  return (
    <>
      {view.alerts.map((a) => (
        <p className="fp-toast fp-val-toast" data-tone="warn" key={a.alert_id}>
          <span>
            {ALERT[a.kind]}
            {a.item_id && ` ${view.items.find((i) => i.item_id === a.item_id)?.title ?? ""}`}
          </span>
          <button type="button" className="fp-text-btn" disabled={busy} onClick={() => void run(() => write((api, id) => api.markAlertSeen(id, a.alert_id)))}>Got it</button>
        </p>
      ))}
      {view.outbox_leftover && (
        <div className="fp-val-stale fp-val-toast" role="status">
          <p>
            A send that did not finish may have left an older package in your outbox. It is no longer what you approved. PartyFact removes
            it at your next change or send, or you can delete it yourself:
          </p>
          <div className="fp-val-row">
            <span className="fp-val-mono">{view.outbox_leftover}</span>
            <Copy text={view.outbox_leftover} label="Copy the path" />
          </div>
        </div>
      )}
      <Outcome error={error} />
    </>
  );
}

function Body() {
  const { id, view } = usePage();
  const [picked, setPicked] = useState<ValidationStage | null>(null);
  // While a form below the step has something that is not saved, its stage stays (#511). Only the step moves on
  const [held, setHeld] = useState<ValidationStage | null>(null);
  useState(() => forgetChoices(id)); // of another visit
  const [answers, setAnswers] = useState(false);
  // Moving on shows the new stage. Not in an effect: that runs after the page is on screen, and
  // took back a stage pressed in between
  const [last, setLast] = useState(view.stage);
  const shown = picked ?? held ?? last;
  const unsaved = useHolds(id, view.facts, shown === "prove");
  if (last !== view.stage) {
    setLast(view.stage);
    setPicked(null);
    setHeld(unsaved ? shown : null);
  } else if (held && !unsaved) setHeld(null);
  // The line led to a form, and what was in it is saved or given up: back to the step, which is far above it
  const [back, setBack] = useState<string | null>(null);
  const show = (stage: ValidationStage) => {
    setBack(null);
    setHeld(null);
    setPicked(stage);
  };
  // What is not saved and has no form on screen has a line, and the line leads back to it
  const left = useLeft(id, view);
  const [to, setTo] = useState<{ left: Left; inStep: boolean } | null>(null);
  const going = useMemo(() => to && { ...to, done: () => setTo(null) }, [to]);
  // Whatever took it has it by then, and what opens later is not meant
  useEffect(() => {
    if (!to) return;
    const over = window.setTimeout(() => setTo(null), 0);
    return () => window.clearTimeout(over);
  }, [to]);
  const goTo = (l: Left) => {
    const { place } = l;
    if (place?.kind === "pasted" && view.sent_at !== null) return show("send"); // its form is open there
    const inStep = place?.kind === "item" && place.item === view.next_step.item_id && ["fix_item", "prove_item"].includes(view.next_step.code);
    if (!inStep) show(place?.kind === "describe" ? "describe" : "prove");
    setTo({ left: l, inStep });
    setBack(inStep ? null : l.key);
  };
  const done = back !== null && !to && !unsaved && !left.some((l) => l.key === back);
  useEffect(() => {
    if (!done) return;
    setBack(null);
    // Once the form that was saved is off the page. Somebody who went on to anything else stays there. On the line that says
    // what an answer did, the page has put the focus itself
    window.setTimeout(() => { if (focusIsFree() || document.activeElement!.matches(".fp-val-took")) goToStep(); }, 0);
  }, [done]);
  // "Show more first" is far above what it opens, so the reader is taken there. Each press counts
  const checklist = useRef<HTMLElement>(null);
  const [asked, setAsked] = useState(0);
  useEffect(() => {
    if (asked === 0) return;
    checklist.current?.focus({ preventScroll: true });
    checklist.current?.scrollIntoView?.({ block: "start" });
  }, [asked]);
  const step = view.next_step.code;
  // Below a package, or it would push Approve down
  const packing = step === "review_package" || step === "send_package";
  return (
    <GoingTo value={going}>
      <header className="fp-val-top">
        <h2 className="fp-val-name-big" id="val-name">{nameText(view.product_name)}</h2>
        <p className="fp-val-sub">{nameText(view.partner_name)}, {typeName(view.track).toLowerCase()}</p>
        {(step === "describe_expectations" || step === "upload_demo") && <ReviewedAgainst type={view.track} />}
      </header>
      <Alerts />
      <StageTrack stage={view.stage} shown={shown} sent={view.sent_at !== null} onShow={show} />
      <UnsavedLine left={left} onGo={goTo} />
      {!packing && <TakeBack />}
      <NextStepDesk onShowAnswers={() => { show("prove"); setAnswers(true); }} onShowMore={() => { show("prove"); setAsked((n) => n + 1); }} />
      {packing && <TakeBack />}
      {shown === "describe" && step !== "describe_expectations" && <DescribePanel />}
      {shown === "show" && (
        <>
          {/* While points are confirmed, the demo plays in the step above */}
          <DemoPanel player={step !== "confirm_points"} />
          <ChecksPanel part="show" />
          <PartnerTypePanel />
          {step !== "upload_demo" && <RecordMore />}
          <FilesPanel />
          {view.files.every((f) => f.state === "removed") && step !== "upload_demo" && <Panel title="Your demo" note="Your demo and your diagram go here, once you have described what they show." />}
        </>
      )}
      {shown === "prove" && (
        <>
          <ChecksPanel part="prove" />
          <CopiedPanel />
          <QuestionsPanel key={String(answers)} open={answers} />
          <ChecklistPanel ref={checklist} />
          <CodePanel />
        </>
      )}
      {(shown === "review" || shown === "send") && view.sent_at === null && !["review_package", "send_package"].includes(step) && (
        <>
          <ChecksPanel part="prove" />
          <Panel
            title="Before anything is sent"
            note="You read the package first: your description, your demo and files, your answers and each item's evidence. Your code never goes in. Nothing is sent until you approve it and then send it."
          >
            <Stops stops={view.stops} />
          </Panel>
        </>
      )}
      {(shown === "review" || shown === "send") && view.sent_at !== null && <><AskedPanel /><SentPanel /></>}
    </GoingTo>
  );
}
