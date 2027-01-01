import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { Point, ValidationFile, ValidationView } from "../api/validations";
import { DemoPlayer, type Cue, type RulerMark } from "./DemoPlayer";
import { usePage } from "./page";
import { Go, Outcome, Panel, Said } from "./parts";
import { focusIsFree, goToStep } from "./StepCard";
import { focusField, draftOf, forgetDraft, useArrive, useUnsaved } from "./unsaved";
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

const marksOf = (points: readonly Point[], file: ValidationFile): RulerMark[] =>
  points
    .filter((p) => p.file_id === file.file_id && p.start_s !== null && p.state !== "dismissed")
    .map((p) => ({ key: p.point_id, at: p.start_s!, label: p.title, state: p.state === "confirmed" ? "seen" : "asked" }));

const many = (n: number) => `${n} ${n === 1 ? "point" : "points"}`;

/** As many as are in sight before anybody asks for all of them (#567). */
const FIRST = 3;

const wordsKey = (validation: string, point: Point) => `${validation}:reword:${point.point_id}`;

/**
 * What a change here does, said before it (#567). An approval is of the exact contents, so every answer ends it. A yes to what
 * the app saw is no change for the comparison; it can only start one that is still to come.
 */
export function effectOf(view: ValidationView): string | null {
  if (view.next_step.code === "send_package") return "Any change here ends your approval, and the app can compare the clip again.";
  if (view.track === null) return null;
  const demos = view.files.filter((f) => f.kind === "demo").map((f) => f.file_id);
  const running = view.work.some((w) => w.kind === "match_evidence" && w.file_id !== null && demos.includes(w.file_id) && ["ready", "running", "waiting"].includes(w.state));
  if (running) return "Your clip is being compared now. If you change or leave out what the app saw, it is compared again.";
  if (view.not_compared?.some((n) => n.file_id && demos.includes(n.file_id))) return "Any answer here can start the comparison of your clip.";
  return "If you change or leave out what the app saw, the clip is compared again.";
}

/** The offer to confirm all that was seen (#532), and the way back from it. It names the points it covers to the server, so one
 * that arrives later, or that another tab answered, is never among them. `waiting`: null while some of them are not in sight. */
function ConfirmAll({ waiting, editing }: { waiting: readonly Point[] | null; editing: readonly string[] }) {
  const { view, write, read, atOnce, setAtOnce } = usePage();
  const { busy, error, run } = useDoing();
  const line = useRef<HTMLParagraphElement>(null);
  const covered = (waiting ?? []).filter((p) => !p.own_look && !editing.includes(p.point_id));
  const left = (waiting ?? []).length - covered.length;
  const stands = view.points.filter((p) => atOnce.includes(p.point_id) && p.state === "confirmed" && !p.edited && !p.clip_withdrawn);
  const say = (state: "confirmed" | "proposed", ids: string[]) =>
    void run(() => write((api, id) => api.answerPoints(id, { state, point_ids: ids }))).then((ok) => {
      if (!ok) return read(); // it can be that the list is not what it was
      setAtOnce(state === "confirmed" ? ids : []);
      window.setTimeout(() => line.current?.focus(), 0); // the button is gone
    });
  if (covered.length === 0 && stands.length === 0) return <Outcome error={error} />;
  return (
    <div className="fp-val-all">
      {stands.length > 0 ? (
        <p className="fp-toast" role="status" tabIndex={-1} ref={line}>
          <span>{stands.length === atOnce.length ? `You confirmed ${many(atOnce.length)} at once.` : `${stands.length} of the ${many(atOnce.length)} you confirmed at once still ${stands.length === 1 ? "stands" : "stand"}.`}</span>
          <button type="button" className="fp-text-btn" disabled={busy} onClick={() => say("proposed", stands.map((p) => p.point_id))}>Take that back</button>
        </p>
      ) : (
        <>
          <p className="fp-val-note" tabIndex={-1} ref={line}>
            If all of it is right, you can say so. The package then says that you confirmed it.
            {view.next_step.code === "send_package" && " That ends your approval too."}
            {left > 0 && ` It leaves out ${many(left)} that you are changing or that ${left === 1 ? "needs" : "need"} a look of ${left === 1 ? "its" : "their"} own.`}
          </p>
          <button type="button" className="fp-val-quiet" disabled={busy} onClick={() => say("confirmed", covered.map((p) => p.point_id))}>
            {left > 0 ? `Confirm the other ${covered.length === 1 ? "point" : many(covered.length)}` : covered.length === 1 ? "Confirm this point" : `Confirm all ${many(covered.length)}`}
          </button>
        </>
      )}
      <Outcome error={error} />
    </div>
  );
}

/** Other words for a moment. They are kept in this tab until they are saved, and named under the stages while this is not on screen. */
function Reword({ point, onDone }: { point: Point; onDone(): void }) {
  const { id: validation, write } = usePage();
  const was = [fullText(point), besides(point)].filter(Boolean).join("\n");
  const [text, setText, saved] = useDraft(wordsKey(validation, point), was, { kind: "moment", point: point.point_id });
  const { busy, error, run } = useDoing();
  const field = useId();
  const box = useRef<HTMLFormElement>(null);
  useEffect(() => focusField(() => box.current), []);
  const close = () => {
    saved();
    onDone();
  };
  return (
    <form
      className="fp-val-form fp-val-reword"
      ref={box}
      onSubmit={(e) => {
        e.preventDefault();
        if (!text.trim()) return;
        void run(() => write((api, id) => api.answerPoint(id, point.point_id, { state: "confirmed", ...pointWords(text, point) }))).then((ok) => ok && close());
      }}
    >
      <div className="fp-val-field">
        <label htmlFor={field}>What it really does here</label>
        <textarea id={field} className="fp-val-input fp-val-area" rows={was.length > TITLE ? 6 : 2} maxLength={DETAIL} value={text} onChange={(e) => setText(e.target.value)} />
        <p className="fp-val-note">The package shows your words and what we wrote.</p>
      </div>
      <div className="fp-val-row fp-val-actions">
        <Go primary={false} busy={busy} busyLabel="Saving" disabled={!text.trim() || (text === was && point.state === "confirmed")}>Save</Go>
        <button type="button" className="fp-text-btn" onClick={close}>Cancel</button>
      </div>
      <Outcome error={error} />
    </form>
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

/** What a put back gave a moment without an answer: `yes`, the page saw a yes before, which the server cannot tell apart from no answer;
 * `maybe`, the page does not know for sure what there was. Only for what is said beside the row: the answer is the server's. */
type CameBack = "yes" | "maybe";
const CAME_BACK: Readonly<Record<CameBack, string>> = {
  yes: "Your yes did not come back with it. If it is right, say so again.",
  maybe: "It is back without an answer. If you had said it is right, say so again.",
};

/** `full`: with what was on screen, which somebody who confirms it has to see. `mark`: say that this one is confirmed, because others are not. `undo`: it was left out just now, and what it was before. */
function PointRow({ point, onPlay, full = false, mark = false, editing = false, onEdit, undo, came, onOut, onBack, onFocus }: {
  point: Point; onPlay: (() => void) | null; full?: boolean; mark?: boolean; editing?: boolean; onEdit?(open: boolean): void; undo?: Point["state"]; came?: CameBack; onOut?(): void;
  /** After a put back, with what the moment is now */
  onBack?(now: Point["state"] | undefined): void;
  /** Where the focus goes once the page shows it: the row can be elsewhere by then, or gone */
  onFocus?(name: string): void;
}) {
  const { id: validation, write, editable } = usePage();
  const { busy, error, run } = useDoing();
  const out = point.state === "dismissed";
  const seen = point.source === "demo" && !point.clip_withdrawn;
  const open = editing && !out;
  const focus = (name: string) => onFocus?.(name);
  const answer = (state: "confirmed" | "dismissed") =>
    void run(() => write((api, id) => api.answerPoint(id, point.point_id, { state }))).then((ok) => {
      if (!ok) return;
      if (state === "dismissed") forgetDraft(wordsKey(validation, point));
      if (state === "dismissed" && onOut) {
        onOut();
        focus("undo");
      }
    });
  // Back from "left out" (#567): the server puts back what it knows was there, the partner's own words or point as theirs, the
  // reader's words without an answer, never a yes that nobody gave. A failed call leaves it left out, as the row still says
  const back = () => {
    let now: Point["state"] | undefined;
    void run(() => write(async (api, id) => {
      const view = await api.putBackPoint(id, point.point_id);
      now = view.points.find((p) => p.point_id === point.point_id)?.state;
      return view;
    })).then((ok) => {
      if (!ok) return;
      onBack?.(now);
      focus("out");
    });
  };
  // Left out before the reader's words were kept: nobody can tell whose words these are, so they are not put back in anybody's name
  const old = out && point.source === "demo" && point.edited === null;
  const press = (name: string, words: string, run: () => void) => (
    <button type="button" className="fp-text-btn" data-do={name} disabled={busy} aria-label={`${words}: ${point.title}`} onClick={run}>{words}</button>
  );
  return (
    <li className="fp-val-point" data-point={point.point_id}>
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
        <Said by={point.source === "partner" || point.edited ? "partner" : point.edited === null ? "either" : "agent"}>
          <p>{fullText(point)}</p>
          {besides(point) && <p className="fp-val-seen">{besides(point)}</p>}
          {full && point.state === "proposed" && point.evidence_text && <p className="fp-val-seen">On screen: {point.evidence_text}</p>}
        </Said>
        {point.edited && point.read_as && <Said by="agent"><p className="fp-val-seen">{point.read_as}</p></Said>}
        {mark && point.state === "confirmed" && <p className="fp-val-note">You confirmed this.</p>}
        {undo && <p className="fp-val-note" role="status">You left this out.</p>}
        {came && point.state === "proposed" && <p className="fp-val-note" role="status">{CAME_BACK[came]}</p>}
        {old && editable && <p className="fp-val-note">This was left out in an earlier version of the app, so it cannot be put back. If it belongs in the package, add it again.</p>}
        {point.own_look && <p className="fp-val-note" data-tone="warn">What looks like a password or a token was seen here. Look at the clip.</p>}
        {point.clip_withdrawn && point.state !== "confirmed" && <p className="fp-val-note">{point.answered === false ? "You did not answer this one." : point.answered ? "You left this out." : "You left this out, or did not answer it."}</p>}
        {point.start_s === null && !out && <p className="fp-val-note">Not in a demo yet. Add a short clip that shows it.</p>}
        {open && onEdit && <Reword point={point} onDone={() => { onEdit(false); focus("words"); }} />}
        {/* Of a removed clip nothing is confirmed any more */}
        {editable && !open && !(point.clip_withdrawn && point.state !== "confirmed") && (
          <div className="fp-val-row fp-val-point-do">
            {undo ? press("undo", "Undo", back) : out ? !old && press("back", "Put back", back) : press("out", seen ? "That's not right" : "Leave out", () => answer("dismissed"))}
            {seen && !out && onEdit && press("words", "Change the words", () => onEdit(true))}
            {(point.own_look || (came && point.state === "proposed")) && !out && press("yes", "That is right", () => answer("confirmed"))}
          </div>
        )}
        <Outcome error={error} />
      </div>
    </li>
  );
}

/** In the step after the reading: the moments that waited for a yes before #567 are not forgotten, and ask for none. */
export function SeenNote() {
  const { view } = usePage();
  if (view.next_step.code !== "confirm_track" || !view.points.some((p) => p.state === "proposed" && !p.clip_withdrawn)) return null;
  return <p className="fp-val-note">What the app saw in your demo is listed under Your demo. You do not have to confirm it.</p>;
}

/** The demo with everything the app saw in it, answered or not (#567), and what the partner added. Nothing has to be done here. */
export function DemoPanel() {
  const { id: validation, view, editable } = usePage();
  const demos = demosOf(view);
  const [fileId, setFileId] = useState<string | null>(null);
  const file = demos.find((f) => f.file_id === fileId) ?? demos[demos.length - 1];
  const unheard = file !== undefined && view.items.some((i) => i.evidence.some((e) => e.file_id === file.file_id && e.sound_read === false));
  const [cue, setCue] = useState<Cue | null>(null);
  const [adding, setAdding] = useState(false);
  const [all, setAll] = useState(false);
  // Words that were typed before a detour or a reload have their field again
  const [editing, setEditing] = useState<readonly string[]>(() => (editable ? view.points.filter((p) => draftOf(wordsKey(validation, p)) !== null).map((p) => p.point_id) : []));
  // Left out just now, and what each was: it keeps its place, with the way back
  const [justOut, setJustOut] = useState<Readonly<Record<string, Point["state"]>>>({});
  const [came, setCame] = useState<Readonly<Record<string, CameBack>>>({});
  // The row says so whenever what the app saw comes back without an answer: the page knows what there was before only for one left out
  // just now, and not for sure even then, as a yes that is still on its way can be a step ahead of the page
  const cameBack = (p: Point, now: Point["state"] | undefined) => {
    const before = justOut[p.point_id];
    setJustOut(({ [p.point_id]: _, ...rest }) => rest);
    if (now === "proposed" && p.source === "demo") setCame((all) => ({ ...all, [p.point_id]: before === "confirmed" ? "yes" : "maybe" }));
  };
  // Where a press sends the focus: found once the page shows it, wherever the row is by then (#567)
  const focusTo = useRef<string | null>(null);
  const [, setAsked] = useState(0);
  useEffect(() => {
    const to = focusTo.current && document.querySelector<HTMLElement>(focusTo.current);
    if (to) {
      focusTo.current = null;
      to.focus();
    }
  });
  // The page moved on while the focus was here: after a press (an approval that ended), or by itself later (a comparison that makes the
  // package the approved one again). The step says what happened
  const within = useRef(false);
  useEffect(() => {
    const on = (e: FocusEvent) => { within.current = e.target instanceof Element && e.target.closest('section[aria-label="Your demo"]') !== null; };
    document.addEventListener("focusin", on);
    return () => {
      document.removeEventListener("focusin", on);
      if (focusTo.current || within.current) window.setTimeout(() => { if (focusIsFree()) goToStep(); }, 0);
    };
  }, []);
  const time = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  useArrive((left) => left.place?.kind === "moment", ({ done }) => {
    setAll(true);
    done();
    focusField(() => list.current?.querySelector("form"));
  });
  if (!file) return null;
  const undoOf = (p: Point) => (editable && p.state === "dismissed" ? justOut[p.point_id] : undefined);
  const focusOn = (p: Point, name: string) => {
    const to = `[data-point="${p.point_id}"] [data-do="${name}"]`;
    focusTo.current = to;
    setAsked((n) => n + 1);
    // What never comes, such as a row that went into a fold, is not waited for
    window.setTimeout(() => { if (focusTo.current === to) focusTo.current = null; }, 3000);
  };
  const here = view.points.filter((p) => !p.clip_withdrawn).sort(inOrder);
  const listed = here.filter((p) => p.state !== "dismissed" || undoOf(p));
  const out = here.filter((p) => p.state === "dismissed" && !undoOf(p));
  const gone = view.points.filter((p) => p.clip_withdrawn).sort(inOrder);
  const waiting = listed.filter((p) => p.state === "proposed");
  // One line more than fits is not worth a press
  const short = !all && listed.length > FIRST + 1;
  const shown = short ? listed.filter((p, i) => i < FIRST || p.own_look) : listed;
  const reading = view.next_step.code === "wait_for_demo" || view.work.some((w) => w.kind === "read_demo" && ["ready", "running", "waiting"].includes(w.state));
  const play = (p: Point) => {
    if (p.file_id) setFileId(p.file_id);
    setCue({ at: p.start_s ?? 0 });
    box.current?.scrollIntoView?.({ block: "nearest" });
  };
  const playOf = (p: Point) => (demos.some((f) => f.file_id === p.file_id) ? () => play(p) : null);
  const note: ReactNode = listed.length === 0 ? (reading ? "What the app sees in it appears here." : null)
    : !editable ? "What the app saw, and what you added."
    : ["This is what the app saw. You do not have to do anything here.", effectOf(view)].filter(Boolean).join(" ");
  return (
    <Panel title="Your demo" note={note}>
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
        <DemoPlayer key={file.file_id} id={validation} file={file} cue={cue} marks={marksOf(view.points, file)} onTime={(s) => (time.current = s)}
          onMark={(key) => { const p = view.points.find((x) => x.point_id === key); if (p) play(p); }} />
        {unheard && <p className="fp-val-note" data-tone="warn">We could not hear this clip. If you explain something aloud, export it again with its sound.</p>}
      </div>
      {shown.length > 0 && (
        <ul className="fp-val-points" aria-label="What your demo shows" ref={list}>
          {shown.map((p) => (
            <PointRow key={p.point_id} point={p} onPlay={playOf(p)} onFocus={(name) => focusOn(p, name)} full={!short} mark={waiting.length > 0 && p.source === "demo" && !p.edited} undo={undoOf(p)}
              editing={editing.includes(p.point_id)}
              onEdit={(open) => setEditing((now) => [...now.filter((k) => k !== p.point_id), ...(open ? [p.point_id] : [])])}
              onOut={() => { setEditing((now) => now.filter((k) => k !== p.point_id)); setJustOut((now) => ({ ...now, [p.point_id]: p.state })); }}
              came={came[p.point_id]} onBack={(now) => cameBack(p, now)} />
          ))}
        </ul>
      )}
      {listed.length > FIRST + 1 && (
        <button type="button" className="fp-text-btn fp-val-start" aria-expanded={!short} onClick={() => setAll(short)}>
          {short ? `Show all ${many(listed.length)}` : "Show fewer"}
        </button>
      )}
      {/* Nobody is offered a yes to what is not in sight */}
      {editable && <ConfirmAll waiting={short ? null : waiting} editing={editing} />}
      {out.length > 0 && (
        <details className="fp-val-fold">
          <summary>{out.length} left out</summary>
          <p className="fp-val-note">The package lists what we saw in a clip and you left out, as long as it has the clip, or another point of it.{editable && " What you put back is listed again: your own words as yours, and what the app saw without an answer."}</p>
          <ul className="fp-val-points">{out.map((p) => <PointRow key={p.point_id} point={p} onPlay={playOf(p)} onFocus={(name) => focusOn(p, name)} onBack={(now) => cameBack(p, now)} />)}</ul>
        </details>
      )}
      {gone.length > 0 && (
        <details className="fp-val-fold">
          <summary>{many(gone.length)} not listed, because you removed the clip</summary>
          <p className="fp-val-note">The package still has the ones you confirmed, and says that their clip was removed. Leave out what should not be in it. It cannot be put back.</p>
          <ul className="fp-val-points">{gone.map((p) => <PointRow key={p.point_id} point={p} onPlay={playOf(p)} />)}</ul>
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
