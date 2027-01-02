import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AskedPanel } from "./Copied";
import { DescribePanel } from "./Describe";
import { FilesPanel } from "./Files";
import { FullChecklist } from "./FullChecklist";
import { NextStepDesk } from "./NextStepDesk";
import { PageContext, usePage, type Page } from "./page";
import { Copy, Outcome, Panel, StageTrack } from "./parts";
import { SentPanel } from "./PackageDesk";
import { RecordMore, scriptInStep } from "./PlanView";
import { Stops } from "./PackageContents";
import { DemoPanel } from "./Points";
import { ReviewedAgainst } from "./ReviewedAgainst";
import { focusIsFree, goToStep, mayMove, useStepCard } from "./StepCard";
import { ThisCheck } from "./ThisCheck";
import { ChecksPanel } from "./Waits";
import { forgetChoices, GoingTo, placeKey, useHolds, useLeft, type Left, type Place } from "./unsaved";
import { UnsavedLine } from "./UnsavedLine";
import { usePlan } from "./usePlan";
import { useDoing, useSettings, useValidation } from "./useValidation";
import { namesCheck, namesReload } from "./waits";
import { ALERT, nameText, stageOf, typeName, type Stage } from "./words";

/** One validation, `#validations/<id>` (#379): where it stands, the one next step, and its stage. */
export function ValidationPage({ id, href, listHref, onCard }: { id: string; href: string; listHref: string; onCard(card: ReactNode): void }) {
  const { view, error, read, write, live } = useValidation(id);
  const [stepWords, setStepWords] = useState<string | null>(null);
  useStepCard(view, stepWords, href, onCard);
  const settings = useSettings();
  const script = usePlan(id, view);
  const [atOnce, setAtOnce] = useState<readonly string[]>([]);
  const [older, setOlder] = useState(false);
  const page = useMemo<Page | null>(
    () => view && { id, view, write, read, atOnce, setAtOnce, stepWords, setStepWords, older, setOlder, script, editable: view.cycle.is_open, settings: settings.view, settingsError: settings.error, readSettings: settings.read, onSettings: settings.put },
    [id, view, write, read, atOnce, stepWords, older, script, settings.view, settings.error, settings.read, settings.put]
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
  const page = usePage();
  const { id, view, script } = page;
  const [picked, setPicked] = useState<Stage | null>(null);
  // While a form below the step has something that is not saved, its stage stays (#511). Only the step moves on
  const [held, setHeld] = useState<Stage | null>(null);
  useState(() => forgetChoices(id)); // of another visit
  // The app fills it in by itself, so it is out of the way until it is asked for (#567). It is under the stage and not in one:
  // what is open in it stays open while a check moves the stage
  const [full, setFull] = useState(false);
  const stage = stageOf(view);
  // Moving on shows the new stage. Not in an effect: that runs after the page is on screen, and
  // took back a stage pressed in between
  const [last, setLast] = useState(stage);
  const shown = picked ?? held ?? last;
  const unsaved = useHolds(id, view.facts, full);
  if (last !== stage) {
    setLast(stage);
    setPicked(null);
    setHeld(unsaved ? shown : null);
  } else if (held && !unsaved) setHeld(null);
  // The line led to a form, and what was in it is saved or given up: back to the step, which is far above it
  const [back, setBack] = useState<string | null>(null);
  // The card opens its fields for whoever comes from a press that asks for them
  const [opened, setOpened] = useState(0);
  const show = (stage: Stage, open = 0) => {
    setOpened(open);
    setBack(null);
    setHeld(null);
    setPicked(stage);
  };
  // What is not saved and has no form on screen has a line, and the line leads back to it
  const left = useLeft(id, view);
  const [to, setTo] = useState<Left | null>(null);
  const going = useMemo(() => to && { left: to, done: () => setTo(null) }, [to]);
  // Whatever took it has it by then, and what opens later is not meant
  useEffect(() => {
    if (!to) return;
    const over = window.setTimeout(() => setTo(null), 0);
    return () => window.clearTimeout(over);
  }, [to]);
  const goTo = (l: Left) => {
    const { place } = l;
    if (place?.kind === "describe") show("describe");
    else if (place?.kind === "moment") show("show");
    else if (place?.kind === "pasted" && view.sent_at !== null) show("send"); // its form is open there
    else setFull(true);
    setTo(l);
    setBack(l.key);
  };
  // A question's answer, opened as the line opens it, with what was typed there before. Its row has the focus after the save
  const answer = (question: string) => {
    const place: Place = { kind: "answer", question };
    setFull(true);
    setTo({ key: placeKey(place), place, forget() {} });
  };
  const done = back !== null && !to && !unsaved && !left.some((l) => l.key === back);
  useEffect(() => {
    if (!done) return;
    setBack(null);
    // Once the form that was saved is off the page. Somebody who went on to anything else stays there. On the line that says
    // what an answer did, the page has put the focus itself
    window.setTimeout(() => { if (focusIsFree() || document.activeElement!.matches(".fp-val-took")) goToStep(); }, 0);
  }, [done]);
  // What leads to it is far above it, so the reader is taken there. Each press counts
  const [asked, setAsked] = useState(0);
  const showMore = () => {
    setFull(true);
    setAsked((n) => n + 1);
  };
  const [came, setCame] = useState(0);
  const toFull = () => {
    setFull(true);
    setCame((n) => n + 1);
  };
  // In place of a script that cannot be trusted. Whoever hides it keeps it hidden
  const inStep = scriptInStep(page);
  const instead = inStep && script.answer?.full_checklist === true;
  useEffect(() => {
    if (instead) setFull(true);
  }, [instead]);
  const toCard = () => show("describe", opened + 1);
  const accepted = () => {
    setPicked(null);
    if (mayMove()) goToStep();
  };
  const step = view.next_step.code;
  // Below a package, or it would push Approve down
  const packing = step === "review_package" || step === "send_package";
  const late = shown === "review" || shown === "send";
  const round = view.cycle.is_open && view.last_sent_check !== null;
  return (
    <GoingTo value={going}>
      <header className="fp-val-top">
        <h2 className="fp-val-name-big" id="val-name">{nameText(view.product_name)}</h2>
        <p className="fp-val-sub">{nameText(view.partner_name)}{view.track && `, ${typeName(view.track).toLowerCase()}`}</p>
        {(step === "describe_expectations" || step === "upload_demo") && <ReviewedAgainst type={view.track} />}
      </header>
      <Alerts />
      <StageTrack stage={stage} shown={shown} sent={view.sent_at !== null} onShow={(stage) => show(stage)} />
      <UnsavedLine left={left} onGo={goTo} />
      <NextStepDesk full={full} onFull={toFull} onShowMore={showMore} onCard={toCard} />
      {shown === "describe" && step !== "describe_expectations" && step !== "confirm_track" && <DescribePanel opened={opened} onAccepted={accepted} />}
      {shown === "show" && (
        <>
          <DemoPanel />
          <ChecksPanel part="show" />
          {step !== "upload_demo" && <RecordMore full={full} onFull={toFull} onCard={toCard} />}
          <FilesPanel />
          {view.files.every((f) => f.state === "removed") && step !== "upload_demo" && <Panel title="Your demo" note="Your demo and your diagram go here, once you have described what they show." />}
        </>
      )}
      {/* A check after a send says why it is there and what comes next, and takes the place of the panel below (#464) */}
      {late && round && <ThisCheck full={full} onGoTo={showMore} onAnswer={answer} />}
      {late && !round && view.sent_at === null && !packing && (
        <Panel title="Before anything is sent" note="You read the package first, and nothing is sent until you approve it.">
          <Stops stops={view.stops} />
        </Panel>
      )}
      {late && view.sent_at !== null && <><AskedPanel onOpened={showMore} /><SentPanel /></>}
      {/* In the review the summary of the package names the rest */}
      {(full || (late && (!packing || namesCheck(view) || namesReload(view)))) && <ChecksPanel part="prove" />}
      <FullChecklist open={full} onOpen={setFull} asked={asked} came={came} linked={inStep} />
    </GoingTo>
  );
}
