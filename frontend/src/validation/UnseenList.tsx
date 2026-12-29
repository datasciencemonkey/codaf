import { useEffect, useId, useRef, useState } from "react";
import type { UnseenLine } from "../api/validations";
import { ApiError } from "../api/views";
import { usePage } from "./page";
import { Go, Outcome, Score } from "./parts";
import { focusIsFree } from "./StepCard";
import { useDoing } from "./useValidation";

/** The lines under their headings, in the server's order. A short list has no headings. */
function grouped(lines: readonly UnseenLine[]) {
  const out: { group: string | null; lines: UnseenLine[] }[] = [];
  for (const line of lines) {
    const last = out.at(-1);
    if (last && last.group === line.group) last.lines.push(line);
    else out.push({ group: line.group, lines: [line] });
  }
  return out;
}

/** A list as it was on screen, with the digest that the server gave it. */
interface Read {
  digest: string;
  lines: readonly UnseenLine[];
}

/** Shorter than anybody needs to see new lines and press for them. */
export const ON_ITS_WAY_MS = 400;

const NEW = <> <span className="fp-tag">New</span></>;

/**
 * What the app did not see in the demo, and one yes to all of it (#567). Every line is in sight, because the partner says yes to
 * each. It holds nothing: Approve under it works without an answer. What they take out stays open and is not asked again.
 * `onYes` hears what is being said yes to before it is saved, and null if it was not. `added`: the package on screen has it.
 */
export function UnseenList({ added, onYes, onEditing }: { added: boolean; onYes(items: ReadonlySet<string> | null): void; onEditing(editing: boolean): void }) {
  const { view, write, read } = usePage();
  const all = view.unseen ?? [];
  const asked = all.filter((l) => !l.left_out);
  // What is taken out while there are boxes
  const [out, setOut] = useState<ReadonlySet<string> | null>(null);
  const [saved, setSaved] = useState<{ half: boolean } | null>(null);
  const { busy, error, run, clear } = useDoing();
  const id = useId();
  const first = useRef<HTMLInputElement>(null);
  const change = useRef<HTMLButtonElement>(null);
  const result = useRef<HTMLDivElement>(null);
  // The list that the partner reads. The lines on screen follow the page, but a yes is only ever to these: a press names them and
  // their digest, so the server refuses it when the list is another one by then, however short before the press it came
  const [begun, setBegun] = useState<Read | null>(null);
  // The list before that one, to name what is new, and the digest of the one that a refusal showed
  const [before, setBefore] = useState<readonly UnseenLine[] | null>(null);
  const [told, setTold] = useState<string | null>(null);
  const digest = view.unseen_digest ?? "";
  const changed = begun !== null && begun.digest !== digest;
  // No answer came, and what was asked is gone: it was saved, or somebody else did it
  const lost = error !== null && (error.status === 0 || error.status >= 500) && asked.length === 0 && begun !== null && (changed || begun.lines.some((l) => !l.left_out));
  const editing = out !== null && all.length > 0 && !lost;
  const shown = editing ? all : asked;
  const yes = shown.filter((l) => !out?.has(l.item_id));
  if (begun === null && shown.length > 0) setBegun({ digest, lines: all });
  // Told that the list is another one, they read this one from here on. Not at once: a press that is already on its way when it
  // comes on screen is still for the one before, and is refused too
  useEffect(() => {
    if (told === null || told !== digest) return;
    const soon = window.setTimeout(() => {
      setTold(null);
      if (!changed || all.length === 0) return;
      setBefore(begun.lines);
      setBegun({ digest, lines: all });
    }, ON_ITS_WAY_MS);
    return () => window.clearTimeout(soon);
  }, [told, digest, changed, begun, all]);
  const known = changed ? begun.lines : before;
  const isNew = (l: UnseenLine) => known !== null && !known.some((k) => k.item_id === l.item_id && k.words === l.words);
  useEffect(() => {
    onEditing(editing);
    return () => onEditing(false);
  }, [editing, onEditing]);
  // Whoever took the list away with a press stands at what came of it, and not somewhere further down
  const [answered, setAnswered] = useState(0);
  useEffect(() => {
    if ((answered === 0 && !lost) || !focusIsFree()) return;
    result.current?.focus({ preventScroll: true });
    result.current?.scrollIntoView?.({ block: "nearest" });
  }, [answered, lost]);

  const edit = (byKey: boolean) => {
    clear();
    if (asked.length === 0) setBegun(null); // they read it from here on
    setOut(new Set(all.filter((l) => l.left_out).map((l) => l.item_id)));
    // The page stays where it is under a finger. With the keyboard the focus has to be in sight
    window.setTimeout(() => first.current?.focus({ preventScroll: !byKey }), 0);
  };
  const cancel = () => {
    clear();
    setOut(null);
    window.setTimeout(() => change.current?.focus(), 0);
  };
  const tick = (item: string) => {
    const next = new Set(out);
    if (!next.delete(item)) next.add(item);
    setOut(next);
  };
  const answer = async () => {
    if (!begun) return;
    const listed = begun.lines.filter((l) => (out ? !out.has(l.item_id) : !l.left_out)).map((l) => l.item_id);
    const byWord = view.score_by_word ?? 0;
    onYes(listed.length > 0 ? new Set(listed) : null);
    const ok = await run(async () => {
      try {
        const next = await write((api, v) => api.claimAll(v, { listed, left_out: begun.lines.map((l) => l.item_id).filter((i) => !listed.includes(i)), digest: begun.digest }));
        setSaved(listed.length > 0 ? { half: (next.score_by_word ?? 0) > byWord } : null);
        setOut(null);
        setBegun(null);
        setBefore(null);
        setAnswered((n) => n + 1);
      } catch (err) {
        // Busy until the list is on screen that the refusal is about. If it cannot be read, the next press is refused as well
        if (err instanceof ApiError && err.code === "draft_changed") await write((api, v) => api.get(v)).then((next) => setTold(next.unseen_digest ?? ""), () => {});
        throw err;
      }
    });
    if (ok) return;
    onYes(null);
    read(); // it is not known what was saved
  };

  if (shown.length === 0) {
    return (
      <>
        {error?.code === "draft_changed" && <p className="fp-val-error" role="alert">This list changed before your answer got here, so nothing was saved.</p>}
        {(saved || lost || all.length > 0) && (
          <div className="fp-val-unseen" ref={result} tabIndex={-1} role="group" aria-label="What we did not see in your demo">
            {lost && <p className="fp-val-error" role="alert">Your answer may have been saved. Look at the package below.</p>}
            {saved && !lost && (
              <>
                <p className="fp-val-took" role="status">{added ? "Saved, and in the package below." : "Saved."} {saved.half ? "Your word counts for half and is marked as your word." : "It is marked as your word."}</p>
                <Score of={view} brief />
              </>
            )}
            {all.length > 0 && (
              <div className="fp-val-row">
                <p className="fp-val-note">You left {all.length} open.</p>
                <button type="button" className="fp-text-btn" ref={change} onClick={(e) => edit(e.detail === 0)}>Change this</button>
              </div>
            )}
          </div>
        )}
      </>
    );
  }
  return (
    <section className="fp-val-unseen" aria-labelledby={id}>
      <h4 className="fp-val-ask-title" id={id}>{shown.length > 1 ? "We did not see these in your demo. Does your app do them?" : "We did not see this in your demo. Does your app do it?"}</h4>
      {editing && <p className="fp-val-note">Untick what it does not do. That stays open.</p>}
      {grouped(shown).map(({ group, lines }, n) => (
        <div key={group ?? ""} role={group ? "group" : undefined} aria-labelledby={group ? `${id}-${n}` : undefined}>
          {group && <h5 id={`${id}-${n}`}>{group}</h5>}
          <ul>
            {lines.map((l) => (
              <li key={l.item_id}>
                {editing ? (
                  <label>
                    <input type="checkbox" ref={l === shown[0] ? first : undefined} checked={!out.has(l.item_id)} disabled={busy} onChange={() => tick(l.item_id)} />
                    <span>{l.words}{isNew(l) && NEW}</span>
                  </label>
                ) : <>{l.words}{isNew(l) && NEW}</>}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {changed && error?.code !== "draft_changed" && <p className="fp-val-note" role="status">This list changed while you were here. Look at it again.</p>}
      <Outcome error={error} />
      <div className="fp-val-row fp-val-actions">
        <Go type="button" primary={false} busy={busy} busyLabel="Saving" onClick={() => void answer()}>
          {yes.length === 0 ? "Leave all of this open" : yes.length === 1 ? "Yes, it does this" : yes.length < shown.length ? `Yes, it does these ${yes.length}` : "Yes, it does all of these"}
        </Go>
        {editing
          ? <button type="button" className="fp-val-quiet" key="cancel" disabled={busy} onClick={cancel}>Cancel</button>
          : <button type="button" className="fp-val-quiet" key="change" ref={change} disabled={busy} onClick={(e) => edit(e.detail === 0)}>Change something</button>}
      </div>
    </section>
  );
}
