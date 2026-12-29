import { useId, useMemo, useRef, useState } from "react";
import type { Point, ValidationFile, ValidationView } from "../api/validations";
import { DemoPlayer, type Cue, type RulerMark } from "./DemoPlayer";
import { usePage } from "./page";
import { Go, Outcome, Panel, Said } from "./parts";
import { useUnsaved } from "./unsaved";
import { useDoing, useDraft } from "./useValidation";
import { clock, nameText, secondsOf } from "./words";

export const demosOf = (view: ValidationView): ValidationFile[] => view.files.filter((f) => f.kind === "demo" && f.state === "checked");

const TITLE = 200;
/** As much as the server keeps of a point. */
const DETAIL = 2000;

/** All that a point says. A long text is in `detail`, and its beginning is the title. */
const fullText = (p: Point) => (p.detail && p.detail.startsWith(p.title) ? p.detail : p.title);
/** What it says besides, when somebody wrote that apart from the title. */
const besides = (p: Point) => (p.detail && !p.detail.startsWith(p.title) ? p.detail : null);

/**
 * A text as the server keeps it: one longer than a title goes in whole as the detail. A short one
 * takes the place of the old detail, or a shortened text would still have its end.
 */
function pointWords(text: string, old: Point): { title: string; detail?: string } {
  const all = text.trim();
  const chars = [...all];
  return chars.length <= TITLE ? { title: all, ...(old.detail && { detail: "" }) } : { title: chars.slice(0, TITLE).join("").trim(), detail: all };
}

const inOrder = (a: Point, b: Point) => (a.start_s ?? Infinity) - (b.start_s ?? Infinity);

const marksOf = (points: readonly Point[], file: ValidationFile, now: string | null): RulerMark[] =>
  points
    .filter((p) => p.file_id === file.file_id && p.start_s !== null && p.state !== "dismissed")
    .map((p) => ({ key: p.point_id, at: p.start_s!, label: p.title, state: p.point_id === now ? "now" : p.state === "confirmed" ? "seen" : "asked" }));

/**
 * "Is this right?", one point at a time (#379): the demo at the moment it was seen, what the app
 * made of it, and yes, change the words, or no. The ruler fills in as they are answered.
 */
export function PointReview() {
  const { id: validation, view, write } = usePage();
  const demos = demosOf(view);
  const read = view.points.filter((p) => p.source === "demo").sort(inOrder);
  const waiting = read.filter((p) => p.state === "proposed");
  const [picked, setPicked] = useState<string | null>(null);
  const point = waiting.find((p) => p.point_id === picked) ?? waiting[0];
  // Kept with its point: another clip that is being read takes the step away for a while
  const [draft, setDraft, saved] = useDraft(`${validation}:reword`, "", { kind: "moment" });
  const edited = draft ? (JSON.parse(draft) as { id: string; text: string }) : null;
  const setEdited = (next: typeof edited) => {
    setDraft(next ? JSON.stringify(next) : "");
    if (!next) saved();
  };
  const [replay, setReplay] = useState<Cue | null>(null);
  const { busy, error, run } = useDoing();
  const field = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const at = point?.start_s ?? null;
  const still = useMemo<Cue | null>(() => (at === null ? null : { at, play: false }), [at, point?.point_id]);
  if (!point) return null;
  const file = demos.find((f) => f.file_id === point.file_id);
  const words = edited?.id === point.point_id ? edited.text : null;
  const answer = (state: "confirmed" | "dismissed", text?: string) =>
    void run(() => write((api, id) => api.answerPoint(id, point.point_id, text === undefined ? { state } : { state, ...pointWords(text, point) }))).then((ok) => {
      if (!ok) return;
      setEdited(null);
      setPicked(null);
      setReplay(null);
      heading.current?.focus(); // the next question, for the keyboard and a screen reader
    });
  return (
    <div className="fp-val-review">
      {file && (
        <DemoPlayer id={validation} file={file} cue={replay ?? still} marks={marksOf(view.points, file, point.point_id)}
          onMark={(key) => {
            setReplay(null);
            setPicked(key);
          }}
        />
      )}
      <h4 className="fp-val-ask-title" tabIndex={-1} ref={heading}>
        Is this right?
        <span className="fp-val-ask-n">
          {read.indexOf(point) + 1} of {read.length}
          {at !== null && `, at ${clock(at)}`}
        </span>
      </h4>
      {words === null ? (
        <Said by="agent">
          <p>{fullText(point)}</p>
          {besides(point) && <p className="fp-val-seen">{besides(point)}</p>}
          {point.evidence_text && <p className="fp-val-seen">On screen: {point.evidence_text}</p>}
        </Said>
      ) : (
        <div className="fp-val-field">
          <label htmlFor={field}>What it really does here</label>
          <textarea id={field} className="fp-val-input fp-val-area" rows={words.length > TITLE ? 6 : 2} maxLength={DETAIL} autoFocus value={words} onChange={(e) => setEdited({ id: point.point_id, text: e.target.value })} />
        </div>
      )}
      <div className="fp-val-row fp-val-actions">
        {words === null ? (
          <>
            <Go type="button" primary busy={busy} busyLabel="Saving" onClick={() => answer("confirmed")}>Yes, that is right</Go>
            <button type="button" className="fp-val-quiet" disabled={busy} onClick={() => setEdited({ id: point.point_id, text: [fullText(point), besides(point)].filter(Boolean).join("\n") })}>Change the words</button>
            <button type="button" className="fp-val-quiet" disabled={busy} onClick={() => answer("dismissed")}>No, leave it out</button>
            {at !== null && file && <button type="button" className="fp-text-btn" onClick={() => setReplay({ at, play: true })}>Play it</button>}
          </>
        ) : (
          <>
            <Go type="button" primary busy={busy} busyLabel="Saving" disabled={!words.trim()} onClick={() => answer("confirmed", words)}>Save and confirm</Go>
            <button type="button" className="fp-text-btn" onClick={() => setEdited(null)}>Cancel</button>
          </>
        )}
      </div>
      <p className="fp-val-note">If you change this or leave it out, the package says so and shows what we wrote. It does not stop you from sending.</p>
      <Outcome error={error} />
    </div>
  );
}

function AddPoint({ file, now, onDone }: { file: ValidationFile | undefined; now(): number; onDone(): void }) {
  const { write } = usePage();
  const [title, setTitle] = useState("");
  const [when, setWhen] = useState(() => (file && now() > 0 ? clock(now()) : ""));
  const { busy, error, run } = useDoing();
  const { touch } = useUnsaved();
  const id = useId();
  const start = when.trim() ? secondsOf(when) : null;
  const wrong = when.trim() !== "" && (start === null || (file?.duration_s != null && start > file.duration_s));
  return (
    <form
      className="fp-val-form fp-val-inset"
      onSubmit={(e) => {
        e.preventDefault();
        if (!title.trim() || wrong) return;
        void run(() => write((api, v) => api.addPoint(v, { title, start_s: start, file_id: start === null ? null : (file?.file_id ?? null) }))).then((ok) => ok && onDone());
      }}
    >
      <div className="fp-val-field">
        <label htmlFor={`${id}-what`}>What your product does with Databricks</label>
        <input id={`${id}-what`} className="fp-val-input" value={title} maxLength={200} autoFocus onChange={(e) => { touch(); setTitle(e.target.value); }} />
      </div>
      {file && (
        <div className="fp-val-field">
          <label htmlFor={`${id}-when`}>Where the demo shows it, as minutes:seconds</label>
          <input id={`${id}-when`} className="fp-val-input fp-val-mono fp-val-short" value={when} placeholder="1:12" inputMode="numeric" aria-invalid={wrong} aria-describedby={`${id}-note`} onChange={(e) => { touch(); setWhen(e.target.value); }} />
          <p className="fp-val-note" id={`${id}-note`} data-tone={wrong ? "warn" : undefined}>
            {wrong ? `Use a time inside the clip, such as ${clock((file.duration_s ?? 60) / 2)}.` : "Leave it empty if the demo does not show it. You can add a clip later."}
          </p>
        </div>
      )}
      <div className="fp-val-row fp-val-actions">
        <Go primary={false} busy={busy} busyLabel="Adding" disabled={!title.trim() || wrong}>Add it</Go>
        <button type="button" className="fp-text-btn" onClick={onDone}>Cancel</button>
      </div>
      <Outcome error={error} />
    </form>
  );
}

function PointRow({ point, onPlay }: { point: Point; onPlay: (() => void) | null }) {
  const { write, editable } = usePage();
  const { busy, error, run } = useDoing();
  const out = point.state === "dismissed";
  return (
    <li className="fp-val-point">
      {onPlay && point.start_s !== null ? (
        <button type="button" className="fp-val-time" onClick={onPlay} aria-label={`Play the demo at ${clock(point.start_s)}: ${point.title}`}>
          {clock(point.start_s)}
        </button>
      ) : (
        <span className="fp-val-time">
          {point.start_s !== null ? clock(point.start_s) : <><span aria-hidden="true">–</span><span className="fp-visually-hidden">No moment in the demo</span></>}
        </span>
      )}
      <div>
        <Said by={point.source === "partner" || point.edited ? "partner" : point.edited === null ? "either" : "agent"}><p>{fullText(point)}</p>{besides(point) && <p className="fp-val-seen">{besides(point)}</p>}</Said>
        {point.edited && point.read_as && <Said by="agent"><p className="fp-val-seen">{point.read_as}</p></Said>}
        {point.start_s === null && !out && <p className="fp-val-note">Not in a demo yet. Add a short clip that shows it.</p>}
        <Outcome error={error} />
      </div>
      {editable && (
        <button type="button" className="fp-text-btn" disabled={busy} aria-label={`${out ? "Put back" : "Leave out"}: ${point.title}`}
          onClick={() => void run(() => write((api, id) => api.answerPoint(id, point.point_id, { state: out ? "confirmed" : "dismissed" })))}>
          {out ? "Put back" : "Leave out"}
        </button>
      )}
    </li>
  );
}

/** The demo with everything it is agreed to show, and what is only claimed. */
export function DemoPanel({ player = true }: { player?: boolean }) {
  const { id: validation, view, editable } = usePage();
  const demos = demosOf(view);
  const [fileId, setFileId] = useState<string | null>(null);
  const file = demos.find((f) => f.file_id === fileId) ?? demos[demos.length - 1];
  const unheard = file !== undefined && view.items.some((i) => i.evidence.some((e) => e.file_id === file.file_id && e.sound_read === false));
  const [cue, setCue] = useState<Cue | null>(null);
  const [adding, setAdding] = useState(false);
  const time = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  if (!file) return null;
  const confirmed = view.points.filter((p) => p.state === "confirmed").sort(inOrder);
  const out = view.points.filter((p) => p.state === "dismissed").sort(inOrder);
  const play = (p: Point) => {
    if (p.file_id) setFileId(p.file_id);
    setCue({ at: p.start_s ?? 0, play: true });
    box.current?.scrollIntoView?.({ block: "nearest" });
  };
  const row = (p: Point) => <PointRow key={p.point_id} point={p} onPlay={player && demos.some((f) => f.file_id === p.file_id) ? () => play(p) : null} />;
  return (
    <Panel title="Your demo" note={confirmed.length > 0 ? undefined : "What it shows appears here once you have confirmed it."}>
      {player && (
        <div ref={box} className="fp-val-deck">
          {demos.length > 1 && (
            <div className="fp-val-clips" role="group" aria-label="Clips">
              {demos.map((f) => (
                <button key={f.file_id} type="button" className="fp-val-clip" aria-pressed={f === file} onClick={() => { setFileId(f.file_id); setCue(null); }}>
                  {nameText(f.name)}
                </button>
              ))}
            </div>
          )}
          <DemoPlayer key={file.file_id} id={validation} file={file} cue={cue} marks={marksOf(view.points, file, null)} onTime={(s) => (time.current = s)}
            onMark={(key) => { const p = view.points.find((x) => x.point_id === key); if (p) play(p); }} />
          {unheard && <p className="fp-val-note" data-tone="warn">We could not hear this clip. If you explain something aloud, export it again with its sound.</p>}
        </div>
      )}
      {confirmed.length > 0 && <ul className="fp-val-points" aria-label="What your demo shows">{confirmed.map(row)}</ul>}
      {out.length > 0 && (
        <details className="fp-val-fold">
          <summary>{out.length} left out</summary>
          <p className="fp-val-note">The package lists what we saw in a clip and you left out, as long as it has the clip, or another point of it.</p>
          <ul className="fp-val-points">{out.map(row)}</ul>
        </details>
      )}
      {editable && (adding ? (
        <AddPoint file={file} now={() => time.current} onDone={() => setAdding(false)} />
      ) : (
        <button type="button" className="fp-val-quiet fp-val-start" onClick={() => setAdding(true)}>Add something we missed</button>
      ))}
    </Panel>
  );
}
