import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import type { RecordingLine, RecordingScript } from "../api/validations";
import { usePage, type Page } from "./page";
import { Copy, Said } from "./parts";
import { EXPORT, UPLOADS } from "./uploads";
import { either, lengthInWords, megabytes, nameText, SOURCE } from "./words";

/** The server's demo script (#568) on the page and as plain text: what to record, only with what applies to this product. */

/** Of what a video cannot show. Nothing that the diagram can show is under it: the diagram is needed (#567). */
export const LATER = "You can share these later. You do not need to.";
/** What a video cannot show, and the architecture diagram can: that one is one of the three things that are needed. */
export const IN_DIAGRAM = "We need your architecture diagram. It can show these.";
const DIAGRAM = "In your diagram";
export const NOT_TRUSTED = "We could not make a plan that we trust. This is everything that counts.";

const many = (n: number, one: string, more = `${one}s`) => `${n} ${n === 1 ? one : more}`;
const minutes = (seconds: number) => [seconds >= 60 && `${Math.floor(seconds / 60)} min`, seconds % 60 > 0 && `${seconds % 60} sec`].filter(Boolean).join(" ");
const DAY = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

/** "Plan 2, 29 December 2026", so that nobody records by an old one. An older validation has no number yet. */
export const planName = ({ number, made_on }: RecordingScript) =>
  `Plan${number === null ? " of" : ` ${number},`} ${DAY.format(new Date(`${made_on}T00:00:00Z`))}`;

export const howMuch = ({ parts, seconds }: RecordingScript) => `${many(parts.length, "clip")}, about ${many(Math.ceil(seconds / 60), "minute")}`;

/** Only when more is open than what stands under "Not clear yet". */
export function notAll({ not_clear, more_open, more_must }: RecordingScript): string | null {
  if (more_open === 0) return null;
  const must = more_must + not_clear.flatMap((o) => o.lines).filter((l) => l.must).length;
  return `This is not everything yet. ${not_clear.length + more_open} questions about your product have no answer${must > 0 ? `, and ${many(must, "must-have")} ${must === 1 ? "depends" : "depend"} on them` : ""}.`;
}

/** What the diagram can show, apart from what is truly not needed. */
const apart = (lines: readonly RecordingLine[]) => ({
  diagram: lines.filter((l) => l.proof.includes("diagram")).map((l) => l.text),
  later: lines.filter((l) => !l.proof.includes("diagram")),
});

/** What proves it instead, each said once. */
function byProof(lines: readonly RecordingLine[]): { how: string; texts: string[] }[] {
  const hows = lines.map((l) => either(l.proof.map((s) => SOURCE[s])));
  return [...new Set(hows)].map((how) => ({ how, texts: lines.filter((_, i) => hows[i] === how).map((l) => l.text) }));
}

function elsewhereText(lines: readonly RecordingLine[]): string {
  const { diagram, later } = apart(lines);
  return [
    "Not visible in a video.",
    diagram.length > 0 && `${IN_DIAGRAM}\n- ${DIAGRAM}: ${diagram.join("; ")}`,
    later.length > 0 && [LATER, ...byProof(later).map((e) => `- With ${e.how}: ${e.texts.join("; ")}`)].join("\n"),
  ].filter(Boolean).join("\n");
}

/** For whoever makes the recording. */
export function planText(plan: RecordingScript, product: string, limit: number | null): string {
  const line = (l: RecordingLine) => `- ${l.text}${l.must ? "" : " (Good to have.)"}\n  ${l.page}`;
  const more = notAll(plan);
  return [
    `${planName(plan)}: what to record for ${nameText(product)}`,
    [
      plan.whole?.text,
      plan.parts.length > 0 && `${howMuch(plan)}.`,
      `Each clip: ${UPLOADS.demo.types}, up to ${megabytes(UPLOADS.demo.max)}.${limit === null ? "" : ` All clips together: up to ${lengthInWords(limit)}.`}`,
      EXPORT,
      more,
    ].filter(Boolean).join("\n"),
    ...plan.parts.map((p, n) => `${n + 1}. ${p.title} (${minutes(p.seconds)})\n${p.lines.map(line).join("\n")}`),
    ...(plan.tip ? [`Tip from the agent: ${nameText(plan.tip)}`] : []),
    ...(plan.elsewhere.length ? [elsewhereText(plan.elsewhere)] : []),
    ...(plan.not_clear.length ? [`Not clear yet\n${plan.not_clear.map((o) => `${o.when}:\n${o.lines.map(line).join("\n")}`).join("\n")}`] : []),
  ].join("\n\n");
}

/** The step on screen has the script, or what stands in its place, and with it the way to the full checklist. */
export const scriptInStep = ({ view, settings, script: { answer } }: Page) =>
  view.next_step.code === "upload_demo" && settings?.ready !== false && answer !== null && (answer.plan !== null || answer.full_checklist);

interface Ways {
  /** The full checklist is open, and the way to it. */
  full: boolean;
  onFull(): void;
  /** To the card, with its fields open. */
  onCard(): void;
}

/** Under the box for the recording, and never in its way: whatever comes of the script, that box works. */
export function WhatToRecord(ways: Ways) {
  const { view, script: { answer, failed } } = usePage();
  // Nothing was accepted yet: only one that was described before the card was there
  if (!view.track || (answer && !answer.plan && !answer.full_checklist)) {
    return (
      <div className="fp-val-plan">
        <p className="fp-val-lede">Say what your product does, and this page tells you what to record.</p>
        <button type="button" className="fp-val-quiet fp-val-start" onClick={ways.onCard}>Say what it does</button>
      </div>
    );
  }
  if (failed) return <Failed />;
  if (!answer) return <p className="fp-val-note" role="status">Getting your demo script…</p>;
  return <><Changed /><Plan {...ways} /></>;
}

function Failed() {
  const { again } = usePage().script;
  return (
    <div className="fp-val-row">
      <p className="fp-val-note" role="status">We could not get your demo script. You can upload a recording without it.</p>
      <button type="button" className="fp-val-quiet" onClick={again}>Try again</button>
    </div>
  );
}

/** Once a demo is there: the script folded away, for the clips that are still to come. */
export function RecordMore(ways: Ways) {
  const { view, editable, script: { answer, failed } } = usePage();
  if (!editable || view.files.every((f) => f.kind !== "demo" || f.state === "removed")) return null;
  if (failed) return <div className="fp-val-more"><Failed /></div>;
  if (!answer?.plan && !answer?.full_checklist) return null;
  return (
    <div className="fp-val-more">
      <Changed />
      <details className="fp-val-fold">
        <summary>Your demo script</summary>
        <p className="fp-val-note">You do not have to record again what your demo shows already.</p>
        <Plan {...ways} />
      </details>
    </div>
  );
}

/** How long the line has to be in sight to count as read. */
export const READ_MS = 2000;
const seenKey = (id: string) => `pf-plan-seen:${id}`;
const seen = (id: string) => {
  try {
    return window.localStorage.getItem(seenKey(id));
  } catch {
    return null; // then it is said once more
  }
};

/**
 * What made this plan another one. The server says it for as long as that plan is the newest, so also a year later. Here it stands
 * until the partner has seen it once: it never goes while they look at it, and the next visit has only the plan's number.
 */
function Changed() {
  const { id, script: { answer } } = usePage();
  if (!answer?.plan || !answer.changed) return null;
  return <ChangedLine key={`${id}:${answer.plan.number}`} id={id} number={String(answer.plan.number)}>{answer.changed}</ChangedLine>;
}

function ChangedLine({ id, number, children }: { id: string; number: string; children: ReactNode }) {
  const [news] = useState(() => seen(id) !== number);
  const line = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (!news) return;
    let soon = 0;
    let inSight = typeof IntersectionObserver === "undefined";
    const count = () => {
      window.clearTimeout(soon);
      if (!inSight || document.visibilityState !== "visible") return;
      soon = window.setTimeout(() => {
        try {
          window.localStorage.setItem(seenKey(id), number);
        } catch { /* it is said once more */ }
      }, READ_MS);
    };
    const io = inSight ? null : new IntersectionObserver((entries) => {
      inSight = entries.at(-1)!.isIntersecting;
      count();
    });
    if (line.current) io?.observe(line.current);
    count();
    document.addEventListener("visibilitychange", count);
    return () => {
      window.clearTimeout(soon);
      io?.disconnect();
      document.removeEventListener("visibilitychange", count);
    };
  }, [news, id, number]);
  return news ? <p className="fp-val-plan-new" ref={line}>{children}</p> : null;
}

function Plan({ full, onFull, onCard }: Ways) {
  const { view, script: { answer } } = usePage();
  const plan = answer?.plan;
  const toFull = <button type="button" className="fp-val-quiet" onClick={onFull}>{full ? "Go to the full checklist" : "See the full checklist"}</button>;
  if (!plan) return <div className="fp-val-plan"><p className="fp-val-lede">{NOT_TRUSTED}</p><div className="fp-val-row">{toFull}</div></div>;
  const more = notAll(plan);
  const toCard = <button type="button" className="fp-val-quiet" onClick={onCard}>Say what it does</button>;
  return (
    <div className="fp-val-plan">
      <div>
        <h4 className="fp-val-plan-title">Record this{plan.parts.length > 0 && `: ${howMuch(plan)}`}</h4>
        <p className="fp-val-note">{planName(plan)}</p>
      </div>
      {more && <div className="fp-val-row"><p className="fp-val-note">{more}</p>{toCard}</div>}
      {plan.whole && <p className="fp-val-lede"><Line line={plan.whole} /></p>}
      {plan.parts.length > 0 && (
        <ol className="fp-val-plan-parts">
          {plan.parts.map((p) => <li key={p.title}><Lines title={p.title} after={minutes(p.seconds)} lines={p.lines} /></li>)}
        </ol>
      )}
      {plan.tip && <Said by="tip">{nameText(plan.tip)}</Said>}
      {plan.elsewhere.length > 0 && (
        <details className="fp-val-fold">
          <summary>Not visible in a video: {many(plan.elsewhere.length, "thing")}</summary>
          <Elsewhere lines={plan.elsewhere} />
        </details>
      )}
      {plan.not_clear.length > 0 && (
        <div className="fp-val-plan-open">
          <h5 className="fp-val-plan-part">Not clear yet:</h5>
          <p className="fp-val-note">{more && `The first ${plan.not_clear.length} of ${plan.not_clear.length + plan.more_open} questions. `}If the answer is yes, record this too.</p>
          {plan.not_clear.map((o) => <Lines key={o.fact_id} title={o.when} lines={o.lines} />)}
          {!more && toCard}
        </div>
      )}
      <div className="fp-val-row">
        <Copy text={planText(plan, view.product_name, view.demo_limit_s)} label="Copy the plan" />
        {toFull}
      </div>
    </div>
  );
}

function Elsewhere({ lines }: { lines: readonly RecordingLine[] }) {
  const { diagram, later } = apart(lines);
  return (
    <>
      {diagram.length > 0 && (
        <>
          <p className="fp-val-note">{IN_DIAGRAM}</p>
          <dl className="fp-val-facts"><dt>{DIAGRAM}</dt><dd>{diagram.map((t) => <span key={t}>{t}</span>)}</dd></dl>
        </>
      )}
      {later.length > 0 && (
        <>
          <p className="fp-val-note">{LATER}</p>
          <dl className="fp-val-facts">
            {byProof(later).map((e) => <Fragment key={e.how}><dt>With {e.how}</dt><dd>{e.texts.map((t) => <span key={t}>{t}</span>)}</dd></Fragment>)}
          </dl>
        </>
      )}
    </>
  );
}

const isPhone = () => typeof window.matchMedia === "function" && window.matchMedia("(max-width: 640px)").matches;

/** On a phone only the titles show at first, so that the whole script is in sight below the box for the recording. */
function Lines({ title, after, lines }: { title: string; after?: string; lines: readonly RecordingLine[] }) {
  const [open] = useState(() => !isPhone());
  return (
    <details className="fp-val-plan-fold" open={open || undefined}>
      <summary><h5 className="fp-val-plan-part">{title}</h5>{after && <> <span className="fp-val-plan-time">{after}</span></>}</summary>
      <ul>{lines.map((l) => <li key={l.item_id}><Line line={l} /></li>)}</ul>
    </details>
  );
}

function Line({ line }: { line: RecordingLine }) {
  return (
    <>
      {line.text} {!line.must && <span className="fp-val-plan-good">Good to have. </span>}
      <a className="fp-link" href={line.page} target="_blank" rel="noreferrer">PWAF page<span className="fp-visually-hidden"> for “{line.text}” (opens in a new tab)</span></a>
    </>
  );
}
