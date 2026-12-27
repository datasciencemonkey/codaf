import { useId, useState } from "react";
import type { ChecklistItem, Evidence } from "../api/validations";
import { waysToShow, type Way } from "./checklistModel";
import { DemoPlayer, type Cue } from "./DemoPlayer";
import { UserAgentForm } from "./Describe";
import { usePage } from "./page";
import { Go, Mark, Outcome, Said } from "./parts";
import { UploadBox } from "./UploadBox";
import { useDoing, useDraft } from "./useValidation";
import { clock, either, EVIDENCE_FROM, EVIDENCE_SAYS, SOURCE, STATUS, WHO } from "./words";

// --- What was found ------------------------------------------------------------------------------

/** One answer an item's status rests on. A moment opens the demo right there. */
function EvidenceRow({ evidence, onPlay }: { evidence: Evidence; onPlay: ((at: number) => void) | null }) {
  const { source, answer, moments, citations, labels, words, reasoning, not_read, log_rows } = evidence;
  if (source === "partner") {
    return (
      <li className="fp-val-evidence">
        <p className="fp-val-evidence-head">You told us this. Databricks will check it.</p>
        {words && <Said by="partner">{words}</Said>}
      </li>
    );
  }
  const said = moments.length > 0 || citations.length > 0 || labels.length > 0 || Boolean(reasoning);
  return (
    <li className="fp-val-evidence">
      <p className="fp-val-evidence-head">
        {EVIDENCE_FROM[source]} {EVIDENCE_SAYS[answer]}
        {source === "log" && log_rows !== null && ` (${log_rows} ${log_rows === 1 ? "row" : "rows"})`}
        {evidence.page !== null && ` (page ${evidence.page})`}.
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
      {not_read.length > 0 && (
        <p className="fp-val-note">
          {not_read.length} {not_read.length === 1 ? "file was" : "files were"} not read: {not_read.slice(0, 3).join(", ")}
          {not_read.length > 3 && ` and ${not_read.length - 3} more`}.
        </p>
      )}
    </li>
  );
}

export function EvidenceList({ item }: { item: ChecklistItem }) {
  const { id, view } = usePage();
  const [open, setOpen] = useState<{ fileId: string; cue: Cue } | null>(null);
  if (item.evidence.length === 0) return null;
  const file = open && view.files.find((f) => f.file_id === open.fileId);
  return (
    <div className="fp-val-evidences">
      {open && file && (
        <div className="fp-val-deck">
          <DemoPlayer key={file.file_id} id={id} file={file} cue={open.cue} />
          <button type="button" className="fp-text-btn" onClick={() => setOpen(null)}>Close the demo</button>
        </div>
      )}
      <ul className="fp-val-evidence-list" aria-label="What we have for this">
        {item.evidence.map((e, i) => (
          <EvidenceRow key={i} evidence={e}
            onPlay={e.source === "demo" && view.files.some((f) => f.file_id === e.file_id) ? (at) => setOpen({ fileId: e.file_id!, cue: { at, play: true } }) : null} />
        ))}
      </ul>
    </div>
  );
}

// --- Ways to show it -----------------------------------------------------------------------------

const WAY: Readonly<Record<Way, string>> = {
  demo: "Upload a clip",
  document: "Upload a document",
  diagram: "Upload a diagram",
  log: "Use your logs",
  repo: "Point to your code",
  tell: "Tell us instead",
};

/** Asks the server to look again at everything that is not settled. */
export function CheckAgain({ primary, label = "Check again" }: { primary: boolean; label?: string }) {
  const { write } = usePage();
  const { busy, error, run } = useDoing();
  return (
    <>
      <div className="fp-val-row fp-val-actions">
        <Go type="button" primary={primary} busy={busy} busyLabel="Starting" onClick={() => void run(() => write((api, id) => api.check(id)))}>{label}</Go>
      </div>
      <Outcome error={error} />
    </>
  );
}

function Repo({ primary }: { primary: boolean }) {
  const { view, write } = usePage();
  const [repo, setRepo] = useState(view.cycle.repo ?? "");
  const { busy, error, run } = useDoing();
  const id = useId();
  return (
    <form className="fp-val-form" onSubmit={(e) => { e.preventDefault(); if (repo.trim()) void run(() => write((api, v) => api.setRepo(v, repo.trim()))); }}>
      <div className="fp-val-field">
        <label htmlFor={id}>A public GitHub repository</label>
        <input id={id} className="fp-val-input fp-val-mono" value={repo} placeholder="owner/name" autoComplete="off" autoCapitalize="none" spellCheck={false} onChange={(e) => setRepo(e.target.value)} />
        <p className="fp-val-note">It is only read, never run or changed, and it is never part of what you send.</p>
      </div>
      <div className="fp-val-row fp-val-actions"><Go primary={primary} busy={busy} busyLabel="Saving" disabled={!repo.trim()}>Save the repository</Go></div>
      <Outcome error={error} />
    </form>
  );
}

function Tell({ item, primary, onDone }: { item: ChecklistItem; primary: boolean; onDone(): void }) {
  const { id: validation, write } = usePage();
  // Kept while a check that finishes moves the page on to another item
  const [words, setWords, saved] = useDraft(`${validation}:${item.item_id}`, "");
  const { busy, error, run } = useDoing();
  const id = useId();
  return (
    <form className="fp-val-form" onSubmit={(e) => { e.preventDefault(); if (words.trim()) void run(() => write((api, v) => api.claim(v, item.item_id, words))).then((ok) => { if (ok) { saved(); onDone(); } }); }}>
      <div className="fp-val-field">
        <label htmlFor={id}>In your own words</label>
        <textarea id={id} className="fp-val-input fp-val-area" rows={3} maxLength={4000} value={words} onChange={(e) => setWords(e.target.value)} />
        <p className="fp-val-note">
          Databricks will check it.{item.who === "partner_confirms" ? "" : " It earns no points until something shows it."}
        </p>
      </div>
      <div className="fp-val-row fp-val-actions"><Go primary={primary} busy={busy} busyLabel="Saving" disabled={!words.trim()}>Save what you said</Go></div>
      <Outcome error={error} />
    </form>
  );
}

function Logs({ primary }: { primary: boolean }) {
  const { view } = usePage();
  if (!view.user_agent_product) return <UserAgentForm primary={primary} />;
  return (
    <>
      <p className="fp-val-note">We look for <span className="fp-val-mono">{view.user_agent_product}</span>. New log lines can take a few hours to arrive.</p>
      <CheckAgain primary={primary} label="Check my logs" />
    </>
  );
}

/** The easiest way is open; the others are one press away. */
export function Ways({ item, primary, startOpen }: { item: ChecklistItem; primary: boolean; startOpen: boolean }) {
  const ways = waysToShow(item);
  const [picked, setPicked] = useState<Way | null>(startOpen ? (ways[0] ?? null) : null);
  const way = picked && ways.includes(picked) ? picked : startOpen ? ways[0] : null;
  if (ways.length === 0) return null;
  return (
    <div className="fp-val-ways">
      {way === "demo" && <UploadBox key="demo" kind="demo" primary={primary} />}
      {way === "document" && <UploadBox key="other" kind="other" primary={primary} />}
      {way === "diagram" && <UploadBox key="diagram" kind="diagram" primary={primary} />}
      {way === "log" && <Logs primary={primary} />}
      {way === "repo" && <Repo primary={primary} />}
      {way === "tell" && <Tell item={item} primary={primary} onDone={() => setPicked(null)} />}
      {ways.some((w) => w !== way) && (
        <div className="fp-val-row" role="group" aria-label={way ? "Other ways to show it" : "Ways to show it"}>
          {way && <span className="fp-val-note">Or</span>}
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

export function ItemStatusLine({ item, must = false }: { item: ChecklistItem; must?: boolean }) {
  const { word, mark } = STATUS[item.status];
  return (
    <p className="fp-val-status">
      <Mark kind={mark} size={14} />
      <span>{word}{word.endsWith(".") ? "" : "."} {WHO[item.who]}.{must && item.must_pass && <strong> Must have.</strong>}</span>
    </p>
  );
}
