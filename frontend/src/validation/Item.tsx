import { useContext, useEffect, useId, useRef, useState } from "react";
import { SAME_SOURCE, type ChecklistItem, type Evidence, type Fact, type ValidationView } from "../api/validations";
import { askMessage, splitSupplier, withSupplier } from "./colleague";
import { waysToShow, type Way } from "./checklistModel";
import { DemoPlayer, type Cue } from "./DemoPlayer";
import { UserAgentForm } from "./Describe";
import { NewCheck } from "./NewCheck";
import { usePage } from "./page";
import { Copy, Go, Mark, Outcome, Said } from "./parts";
import { answerFirst } from "./questions";
import { UploadBox } from "./UploadBox";
import { focusField, InStep, useArrive } from "./unsaved";
import { useDoing, useDraft } from "./useValidation";
import { atAbout, waitsOf, whyUnchecked } from "./waits";
import { clock, either, EVIDENCE_FROM, EVIDENCE_SAYS, fromCheck, MAY_NOT_APPLY, nameText, SOURCE, STATUS, WHO } from "./words";

// --- What was found ------------------------------------------------------------------------------

/** Unread files named before "and N more". */
const UNREAD = 5;

/** One answer an item's status rests on. A moment opens the demo right there. */
function EvidenceRow({ evidence, file, onPlay }: { evidence: Evidence; file: string | null; onPlay: ((at: number) => void) | null }) {
  const { source, answer, moments, citations, labels, words, reasoning, not_read, log_rows } = evidence;
  if (source === "partner") {
    return (
      <li className="fp-val-evidence">
        <p className="fp-val-evidence-head">You told us this{evidence.from_check === null ? "" : ` in check ${evidence.from_check}`}. Databricks will check it.</p>
        {words && <Said by="partner">{words}</Said>}
      </li>
    );
  }
  // With two diagrams, "your diagram" is not enough to know which one is meant
  const where = [file, evidence.page !== null && `page ${evidence.page}`].filter(Boolean).join(", ");
  const said = moments.length > 0 || citations.length > 0 || labels.length > 0 || Boolean(reasoning);
  return (
    <li className="fp-val-evidence">
      <p className="fp-val-evidence-head">
        {EVIDENCE_FROM[source]} {EVIDENCE_SAYS[answer]}{fromCheck(evidence.from_check)}
        {source === "log" && log_rows !== null && ` (${log_rows} ${log_rows === 1 ? "row" : "rows"})`}
        {where && ` (${where})`}.
      </p>
      {said && (
        <Said by="agent">
          {moments.map((m, i) => (
            <div className="fp-val-moment" key={i}>
              {onPlay ? (
                <button type="button" className="fp-val-time" onClick={() => onPlay(m.start_s)} aria-label={`Play the demo at ${clock(m.start_s)}: ${m.what}`}>{clock(m.start_s)}</button>
              ) : (
                <span className="fp-val-time">{clock(m.start_s)}</span>
              )}
              <p>
                {m.what}
                {m.on_screen && <span className="fp-val-seen">On screen: {m.on_screen}</span>}
              </p>
            </div>
          ))}
          {reasoning && <p>{reasoning}</p>}
          {citations.map((c, i) => (
            <pre className="fp-val-cite" key={i}>{`${c.path}:${c.line}\n${c.text}`}</pre>
          ))}
          {labels.length > 0 && <p>It says: {labels.join(", ")}</p>}
        </Said>
      )}
      {evidence.sound_read === false && <p className="fp-val-note" data-tone="warn">We could not hear this clip, so only the picture was used.</p>}
      {not_read.length > 0 && (
        <div className="fp-val-unread">
          <p className="fp-val-note">{not_read.length === 1 ? "One file could not be read:" : `${not_read.length} files could not be read:`}</p>
          <ul className="fp-val-plain">
            {not_read.slice(0, UNREAD).map((path) => <li className="fp-val-mono" key={path}>{path}</li>)}
            {not_read.length > UNREAD && <li>and {not_read.length - UNREAD} more</li>}
          </ul>
        </div>
      )}
    </li>
  );
}

export function EvidenceList({ item }: { item: ChecklistItem }) {
  const { id, view } = usePage();
  const [open, setOpen] = useState<{ fileId: string; cue: Cue } | null>(null);
  const unchecked = whyUnchecked(view, item);
  const note = unchecked && <p className="fp-val-note" data-tone="warn">Not checked in your logs. {unchecked}</p>;
  if (item.evidence.length === 0) return note;
  const file = open && view.files.find((f) => f.file_id === open.fileId);
  const nameOf = (id: string | null) => {
    const named = view.files.find((f) => f.file_id === id);
    return named ? nameText(named.name) : null;
  };
  return (
    <div className="fp-val-evidences">
      {note}
      {open && file && (
        <div className="fp-val-deck">
          <DemoPlayer key={file.file_id} id={id} file={file} cue={open.cue} />
          <button type="button" className="fp-text-btn" onClick={() => setOpen(null)}>Close the demo</button>
        </div>
      )}
      <ul className="fp-val-evidence-list" aria-label="What we have for this">
        {item.evidence.map((e, i) => (
          <EvidenceRow key={i} evidence={e} file={nameOf(e.file_id)}
            onPlay={e.source === "demo" && view.files.some((f) => f.file_id === e.file_id) ? (at) => setOpen({ fileId: e.file_id!, cue: { at, play: true } }) : null} />
        ))}
      </ul>
    </div>
  );
}

// --- Ways to show it -----------------------------------------------------------------------------

const WAY: Readonly<Record<Way | "ask", string>> = {
  demo: "Upload a clip",
  document: "Upload a document",
  diagram: "Upload a diagram",
  log: "Use your logs",
  repo: "Point to your code",
  tell: "Tell us instead",
  ask: "Ask a colleague",
};

const CHECK_AGAIN = "Check again";
/** Asks the server to look again at everything that is not settled, unless that would bring nothing. */
export function CheckAgain({ primary, label = CHECK_AGAIN }: { primary: boolean; label?: string }) {
  const { view, write } = usePage();
  const { busy, error, run } = useDoing();
  const vain = label === CHECK_AGAIN ? view.check_note : null;
  if (vain) return <p className="fp-val-lede">{vain}</p>;
  return (
    <>
      <div className="fp-val-row fp-val-actions">
        <Go type="button" primary={primary} busy={busy} busyLabel="Starting" onClick={() => void run(() => write((api, id) => api.check(id)))}>{label}</Go>
      </div>
      <Outcome error={error} />
    </>
  );
}

function Repo({ item, primary }: { item: string; primary: boolean }) {
  const { id: validation, view, write } = usePage();
  const [repo, setRepo, saved] = useDraft(`${validation}:repo`, view.cycle.repo ?? "", { kind: "item", item, way: "repo" });
  const { busy, error, run } = useDoing();
  const id = useId();
  return (
    <form className="fp-val-form" onSubmit={(e) => { e.preventDefault(); if (repo.trim()) void run(() => write((api, v) => api.setRepo(v, repo.trim()))).then((ok) => ok && saved()); }}>
      <div className="fp-val-field">
        <label htmlFor={id}>A public GitHub repository</label>
        <input id={id} className="fp-val-input fp-val-mono" value={repo} placeholder="owner/name" autoComplete="off" autoCapitalize="none" spellCheck={false} onChange={(e) => setRepo(e.target.value)} />
        <p className="fp-val-note">It is only read, never run or changed, and it is never part of what you send.</p>
      </div>
      <div className="fp-val-row fp-val-actions"><Go primary={primary} busy={busy} busyLabel="Saving" disabled={!repo.trim()}>Save the repository</Go></div>
      <Outcome error={error} />
      {/* Its newest commit is read in a new check only, and this is where to start one */}
      {error?.code === SAME_SOURCE && <NewCheck />}
    </form>
  );
}

function Tell({ item, primary, onDone }: { item: ChecklistItem; primary: boolean; onDone(): void }) {
  const { id: validation, write } = usePage();
  // A new answer replaces the one before it, so that one is what there is to change
  const before = splitSupplier(item.evidence.find((e) => e.source === "partner")?.words ?? "");
  // Kept while a check that finishes moves the page on to another item
  const place = { kind: "item", item: item.item_id, way: "tell" } as const;
  const [words, setWords, saved] = useDraft(`${validation}:${item.item_id}`, before.words, place);
  const [from, setFrom, savedFrom] = useDraft(`${validation}:${item.item_id}:from`, before.from, place);
  const { busy, error, run } = useDoing();
  const id = useId();
  const text = withSupplier(words, from);
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!words.trim()) return;
        void run(() => write((api, v) => api.claim(v, item.item_id, text))).then((ok) => {
          if (!ok) return;
          saved();
          savedFrom();
          onDone();
        });
      }}
    >
      <div className="fp-val-field">
        <label htmlFor={id}>In your own words</label>
        <textarea id={id} className="fp-val-input fp-val-area" rows={3} maxLength={3800} value={words} onChange={(e) => setWords(e.target.value)} />
      </div>
      <div className="fp-val-field">
        <label htmlFor={`${id}-from`}>Who supplied the answer or the file, if not you</label>
        <input id={`${id}-from`} className="fp-val-input" value={from} maxLength={120} placeholder="Dana, platform team" autoComplete="off" onChange={(e) => setFrom(e.target.value)} />
        <p className="fp-val-note">
          Both go into the package, and Databricks will check them.{item.who === "partner_confirms" ? "" : " Words alone earn no points: something has to show it."}
        </p>
      </div>
      <div className="fp-val-row fp-val-actions"><Go primary={primary} busy={busy} busyLabel="Saving" disabled={!words.trim()}>Save what you said</Go></div>
      <Outcome error={error} />
    </form>
  );
}

function Ask({ item, onNote }: { item: ChecklistItem; onNote(): void }) {
  const { view } = usePage();
  const message = askMessage(view, item);
  return (
    <div className="fp-val-form">
      <div className="fp-val-code">
        <div className="fp-val-row">
          <p className="fp-val-code-title">A message to send them</p>
          <Copy text={message} label="Copy the message" />
        </div>
        <div className="fp-val-message" tabIndex={0} role="group" aria-label="The message">{message}</div>
      </div>
      <div className="fp-val-row">
        <button type="button" className="fp-val-quiet" onClick={onNote}>Note who supplied it</button>
        <p className="fp-val-note">They need no account. Upload what they send you, or save their answer.</p>
      </div>
    </div>
  );
}

function Logs({ item, primary }: { item: ChecklistItem; primary: boolean }) {
  const { view } = usePage();
  const { logsAt, logsHeld } = waitsOf(view, "prove");
  // Some searches need no User-Agent, and what one of those found is cleared by another search
  const found = item.evidence.some((e) => e.source === "log" && e.answer === "contradicts");
  if (!view.user_agent_product && !found) return <UserAgentForm item={item.item_id} primary={primary} />;
  return (
    <>
      {view.user_agent_product && <p className="fp-val-note">We look for <span className="fp-val-mono">{view.user_agent_product}</span>. {logsAt ? `There is nothing from it in the logs yet. The app looks again ${atAbout(logsAt)}.` : "New log lines can take a few hours to arrive."}</p>}
      {/* The server keeps the time it has set: a press before it would search nothing */}
      {!logsHeld && <CheckAgain primary={primary} label="Check my logs" />}
    </>
  );
}

/**
 * The ways to show an item, easiest first. The logs come last once two searches in a row failed:
 * the step then asks for another way, and that one has to be open.
 */
export function waysFor(view: ValidationView, item: ChecklistItem): Way[] {
  const ways = waysToShow(item);
  const last = view.work.filter((w) => w.kind === "log_check" && w.state !== "cancelled").slice(-2);
  const against = item.evidence.some((e) => e.source === "log" && e.answer === "contradicts");
  if (against || last.length < 2 || last.some((w) => w.state !== "failed") || !ways.includes("log")) return ways;
  const others = ways.filter((w) => w !== "log" && w !== "tell");
  return [...others, "log", ...ways.filter((w) => w === "tell")];
}

/** The easiest way is open; the others are one press away. */
export function Ways({ item, primary, startOpen }: { item: ChecklistItem; primary: boolean; startOpen: boolean }) {
  const { view } = usePage();
  const proofs = waysFor(view, item);
  // A colleague can help with anything that is still the partner's to answer, shown already or not
  const ways: (Way | "ask")[] = ["databricks", "not_applicable"].includes(item.status) ? [] : [...proofs, "ask"];
  const [picked, setPicked] = useState<Way | "ask" | null>(startOpen ? (ways[0] ?? null) : null);
  // A text that was not saved is written on here, also if the item needs that way no more
  const inStep = useContext(InStep);
  const [back, setBack] = useState<Way | null>(null);
  // "tell" also opens from the note under a colleague's message, on an item that needs nothing more
  const way = picked && (ways.includes(picked) || ((picked === "tell" || picked === back) && ways.length > 0)) ? picked : startOpen ? ways[0] : null;
  // A way that is opened takes its own button away: focus goes on into what it opened
  const box = useRef<HTMLDivElement>(null);
  const before = useRef(picked);
  useEffect(() => {
    if (before.current === picked) return;
    before.current = picked;
    if (document.activeElement === document.body) box.current?.querySelector<HTMLElement>("input:not([hidden]), textarea, button")?.focus();
  }, [picked]);
  useArrive((l, step) => step === inStep && l.place?.kind === "item" && l.place.item === item.item_id, (going) => {
    if (going.left.place?.kind !== "item") return;
    setBack(going.left.place.way);
    setPicked(going.left.place.way);
    going.done();
    focusField(() => box.current);
  });
  if (ways.length === 0) return null;
  // Until the logs are searched again there is nothing to press there, so nothing to choose "or" from
  const waiting = way === "log" && view.user_agent_product !== null && waitsOf(view, "prove").logsHeld;
  return (
    <div className="fp-val-ways" ref={box}>
      {way === "demo" && <UploadBox key="demo" kind="demo" primary={primary} />}
      {way === "document" && <UploadBox key="other" kind="other" primary={primary} />}
      {way === "diagram" && <UploadBox key="diagram" kind="diagram" primary={primary} />}
      {way === "log" && <Logs item={item} primary={primary} />}
      {way === "repo" && <Repo item={item.item_id} primary={primary} />}
      {way === "tell" && <Tell item={item} primary={primary} onDone={() => setPicked(null)} />}
      {way === "ask" && <Ask item={item} onNote={() => setPicked("tell")} />}
      {ways.some((w) => w !== way) && (
        <div className="fp-val-row" role="group" aria-label={way ? "Other ways to show it" : "Ways to show it"}>
          {way && !waiting && <span className="fp-val-note">Or</span>}
          {ways.filter((w) => w !== way).map((w) => (
            <button key={w} type="button" className="fp-val-quiet" onClick={() => setPicked(w)}>
              {w === "tell" && item.who === "partner_confirms" ? "Confirm it in your words" : WAY[w]}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Said only when one kind of proof is not enough; otherwise the ways themselves say it. */
export function needs(item: ChecklistItem): string | null {
  if (item.unmet.length < 2 || item.status === "not_applicable") return null;
  return `It needs both: ${item.unmet.map((group) => either(group.map((s) => SOURCE[s]))).join(", and ")}.`;
}

/** What is said of an item: its status, unless nobody said yet whether it applies. */
export const standing = (item: ChecklistItem, facts: readonly Fact[]) => (answerFirst(item, facts) ? MAY_NOT_APPLY : STATUS[item.status]);

export function ItemStatusLine({ item, must = false }: { item: ChecklistItem; must?: boolean }) {
  const { word, mark } = standing(item, usePage().view.facts);
  return (
    <p className="fp-val-status">
      <Mark kind={mark} size={14} />
      <span>{word}{word.endsWith(".") ? "" : "."} {WHO[item.who]}.{must && item.must_pass && <strong> Must have.</strong>}</span>
    </p>
  );
}
