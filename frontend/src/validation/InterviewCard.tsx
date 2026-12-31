import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { CARD_CHANGED, type InterviewCard as Card, type InterviewChoice, type InterviewLine } from "../api/validations";
import { ApiError } from "../api/views";
import { UserAgentField } from "./Describe";
import { usePage } from "./page";
import { Go, Outcome, Said } from "./parts";
import { TypeOptions } from "./PartnerType";
import { focusIsFree, mayMove } from "./StepCard";
import { ON_ITS_WAY_MS } from "./UnseenList";
import { isTyped, useInterview, useTyped, type Typed } from "./useInterview";
import { readUserAgent } from "./userAgent";
import { useDoing } from "./useValidation";
import { clock, nameText, typeName } from "./words";

/** Each says only what the press does. A new script comes from an answer or the type, and never from what is in `TEXTS`. */
export const ACCEPT = "Accept and generate demo script";
export const ACCEPT_TEXTS = "Accept";
const ACCEPT_AFTER_A_SEND = "Start a new check with this answer";
export const JUST_CONFIRMING = "Just confirming: your app does not do these things";
const MOST = 8000;
/** `LIST_GROUPS`, in the server's order: the three lists of a card are shown as one here. */
const GROUPS = ["People and AI", "Data", "How it connects", "Running and protecting"];
const CHOICES: readonly [InterviewChoice, string][] = [["yes", "Does it"], ["no", "Does not"], ["unclear", "Not sure"]];
const NEW = <> <span className="fp-tag">New</span></>;

/** Under their headings when there are more than five. */
function grouped(lines: readonly InterviewLine[]): { group: string | null; lines: InterviewLine[] }[] {
  if (lines.length <= 5) return lines.length ? [{ group: null, lines: [...lines] }] : [];
  const names = [...GROUPS, ...lines.map((l) => l.group).filter((g) => !GROUPS.includes(g))];
  return [...new Set(names)].map((group) => ({ group, lines: lines.filter((l) => l.group === group) })).filter((g) => g.lines.length > 0);
}

/**
 * What the product is and does, on one card (#568), and the one press that makes it count. It works with no talk and no model.
 * `fill`: the first time, all lines to tick. `change`: each line with its answer. Both lead to the summary, and only that has the
 * press. For somebody who accepted a card before, the summary has only what they changed.
 *
 * `opened` counts the presses elsewhere on the page that ask for the fields.
 */
export function InterviewCard({ primary, opened = 0, onAccepted }: { primary: boolean; opened?: number; onAccepted?(): void }) {
  const { view, setStepWords } = usePage();
  const { card, error, read, again, save } = useInterview();
  const { typed, change, put, done } = useTyped();
  // What another tab changed while the fields were open here: facts and texts that are not as the fields had them
  const [theirs, setTheirs] = useState<ReadonlySet<string>>(new Set());
  const heading = useRef<HTMLHeadingElement>(null);
  const toHeading = () => void window.setTimeout(() => toTop(heading.current), 0);
  const open = () => {
    if (!card) return;
    change({ open: true, ...(card.track && card.missing.length === 0 && { was: card.track }) });
    toHeading();
  };
  const seen = useRef(0);
  useEffect(() => {
    if (!card || seen.current === opened) return;
    seen.current = opened;
    open();
  }, [card, opened]);
  const editing = card !== null && (typed.open === true || isTyped(typed) || card.missing.length > 0);
  // As the page's step, it says what is on it. The first time that is what the server says
  const token = card && tokenIn(card);
  const words = !primary || !card || (editing && !typed.was) ? null : editing ? "Change what is not right, then read it once more." : token ? `Change the ${token.names} first, then accept.` : "Read this once, then accept it.";
  useEffect(() => {
    setStepWords(words);
    return () => setStepWords(null);
  }, [words, setStepWords]);
  if (!card) {
    return error
      ? <div className="fp-val-form"><Outcome error={error} /><button type="button" className="fp-val-quiet fp-val-start" onClick={read}>Try again</button></div>
      : <p className="fp-val-note">Reading what we have…</p>;
  }
  return (
    <div className="fp-val-card">
      {/* The first time the page has just said so, right above */}
      {(!editing || !primary || typed.was) && <h4 className="fp-val-ask-title" tabIndex={-1} ref={heading}>{nameText(card.product_name)}, by {nameText(card.partner_name)}</h4>}
      {editing
        ? <Fields card={card} typed={typed} primary={primary} change={change} save={save} onDone={(saved, theirs) => { setTheirs(theirs); if (saved) put({ pending: true }); else done(); if (mayMove()) toHeading(); }} />
        : <Summary card={card} theirs={theirs} primary={primary} again={again} heading={heading} pending={typed.pending === true} onChange={open} onAccepted={(there) => { done(); if (there) onAccepted?.(); }} key={view.validation_id} />}
    </div>
  );
}

/** The card is to be read from its start. As the page's step, that is the step's own title, right above. */
function toTop(heading: HTMLElement | null) {
  heading?.focus({ preventScroll: true });
  (heading?.closest(".fp-val-desk") ?? heading)?.scrollIntoView?.({ block: "start" });
}

/** What the server puts in place of what looks like a token (`TAKEN_OUT`). It refuses a name with it. */
export const TAKEN_OUT = "[a password or token was removed]";

/** Which name has that, in words. */
function tokenIn(names: Pick<Card, "partner_name" | "product_name">) {
  const [company, product] = [names.partner_name, names.product_name].map((n) => n.includes(TAKEN_OUT));
  if (company && product) return { had: "Both names had", names: "names", it: "them" };
  return company || product ? { had: `The ${company ? "company" : "product"} name had`, names: "name", it: "it" } : null;
}

type Save = ReturnType<typeof useInterview>["save"];

function Fields({ card, typed, primary, change, save, onDone }: { card: Card; typed: Typed; primary: boolean; change(next: Typed): void; save: Save; onDone(saved: boolean, theirs: ReadonlySet<string>): void }) {
  const { view } = usePage();
  const id = useId();
  const saving = useDoing();
  const listing = useDoing();
  const text = (name: "partner_name" | "product_name" | "description" | "user_agent") => typed[name] ?? card[name] ?? "";
  const track = typed.track ?? card.track ?? view.proposed_track;
  // The lines are those of a type, and the server has them: so the type is saved as soon as it is picked. Nothing counts yet
  const here = card.track === track;
  useEffect(() => {
    if (here || track === null || saving.busy || listing.busy || listing.error) return;
    change({ open: true });
    void listing.run(() => save(() => ({ track })));
  }, [here, track, saving.busy, listing.busy, listing.error]);

  const lines = [...card.does, ...card.not_clear, ...card.does_not];
  const first = lines.every((l) => l.source === "list" || l.source === null);
  /** What a line says as it stands. The first time, what is not ticked is a no: the summary shows it once more. */
  const stands = (l: InterviewLine, of: Card): InterviewChoice =>
    typed.choices?.[l.fact_ids[0]] ?? (of.does.includes(l) ? "yes" : of.does_not.includes(l) || (first && l.source === null) ? "no" : "unclear");
  const choose = (l: InterviewLine, value: InterviewChoice) => change({ choices: { ...typed.choices, [l.fact_ids[0]]: value } });

  const agent = readUserAgent(text("user_agent"));
  const token = tokenIn({ partner_name: text("partner_name"), product_name: text("product_name") });
  const names = text("partner_name").trim() !== "" && text("product_name").trim() !== "";
  const wants =
    text("description").trim() === "" ? "Write a sentence or two first."
    : track === null ? "Choose how it works with Databricks first."
    : !here ? "The list for this type comes first."
    : !names ? "Fill in both names first."
    : token ? `${token.had} what looks like a password or a token. Take “${TAKEN_OUT}” out of ${token.it} first.`
    : agent && "problem" in agent ? "Correct the User-Agent first, or leave it empty."
    : null;
  // The fields are locked while they are saved, which drops the focus: after a refusal it goes back
  const focused = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (!saving.busy && saving.error && focusIsFree()) focused.current?.focus();
  }, [saving.busy, saving.error]);
  const body = (now: Card) => {
    const choices: Record<string, InterviewChoice> = {};
    for (const l of [...now.does, ...now.not_clear, ...now.does_not]) {
      const value = stands(l, now);
      // A yes is one to the first only: the other comes back as a line of its own
      for (const f of value === "yes" ? l.fact_ids.slice(0, 1) : l.fact_ids) choices[f] = value;
    }
    const agent = typed.user_agent?.trim() ? typed.user_agent : undefined;
    return {
      choices, track: track!, ...(agent && { user_agent: agent }),
      partner_name: typed.partner_name ?? now.partner_name, product_name: typed.product_name ?? now.product_name, description: typed.description ?? now.description ?? "",
    };
  };
  const show = () => saving.run(async () => {
    const here = body(card);
    let sent = here;
    const next = await save((now) => (sent = body(now)));
    const theirs = new Set<string>([
      ...Object.keys(sent.choices).filter((f) => sent.choices[f] !== here.choices[f]),
      ...(["partner_name", "product_name", "description"] as const).filter((n) => sent[n] !== here[n]),
      ...(!here.user_agent && next.user_agent !== card.user_agent ? ["user_agent"] : []),
    ]);
    onDone(true, theirs);
  });
  const cancel = () => saving.run(async () => {
    if (card.track !== typed.was) await save(() => ({ track: typed.was! }));
    onDone(false, new Set());
  });
  const compared = view.items.some((i) => i.evidence.some((e) => e.source !== "partner"));
  const left = MOST - text("description").length;
  // Open for whoever comes to change something, or has typed in it
  const [more] = useState(!first || token !== null || typed.partner_name !== undefined || typed.product_name !== undefined || typed.user_agent !== undefined);
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (wants) return;
        focused.current = document.activeElement as HTMLElement | null;
        void show();
      }}
    >
      <fieldset className="fp-val-fieldset fp-val-form" disabled={saving.busy}>
        <div className="fp-val-field">
          <label htmlFor={`${id}-d`}>What it does with Databricks, in your own words</label>
          <textarea id={`${id}-d`} className="fp-val-input fp-val-area" rows={5} maxLength={MOST} value={text("description")} onChange={(e) => change({ description: e.target.value })} aria-describedby={`${id}-dn`}
            placeholder="A person signs in, picks tables, and our product cleans them and writes the result back." />
          <p className="fp-val-note" id={`${id}-dn`}>
            {left < 500
              ? `${left} characters left.`
              : compared
                ? "After a change you may be asked to check your evidence again. What is proven stays if the app can tell that only the wording changed."
                : "Three or four sentences do: who signs in, what it reads and writes, and what the customer gets."}
          </p>
        </div>
        {view.track === null && view.proposed_track && (
          <div className="fp-val-suggest">
            <p className="fp-val-lede">From your demo, this looks like: {typeName(view.proposed_track)}.</p>
            {view.proposed_track_reason && <Said by="agent">{view.proposed_track_reason}</Said>}
          </div>
        )}
        <fieldset className="fp-val-fieldset">
          <legend>How does it work with Databricks?</legend>
          <TypeOptions name={`${id}-t`} value={track} onChange={(type) => { listing.clear(); change({ track: type }); }} />
        </fieldset>
        {view.track && track !== view.track && <p className="fp-val-note" data-tone="warn">Another type has another checklist. Your files stay, and everything is checked again.</p>}
        {!here && track !== null && !listing.error && <p className="fp-val-note" role="status">Getting the list for this type…</p>}
        {listing.error && (
          <div className="fp-val-row">
            <Outcome error={listing.error} />
            <button type="button" className="fp-val-quiet" onClick={listing.clear}>Try again</button>
          </div>
        )}
        {here && lines.length > 0 && (
          <section className="fp-val-lines" aria-labelledby={`${id}-l`}>
            <h4 className="fp-val-ask-title" id={`${id}-l`}>What does it do?</h4>
            {first && <p className="fp-val-note">Tick all that it does. You see the rest once more, and can say there if you are not sure.</p>}
            <Groups lines={lines} id={id}>
              {(l) => first
                ? <label><input type="checkbox" checked={stands(l, card) === "yes"} onChange={(e) => choose(l, e.target.checked ? "yes" : "no")} /><span>{l.words}</span></label>
                : <Choice line={l} value={stands(l, card)} name={`${id}-${l.fact_ids[0]}`} onChange={(v) => choose(l, v)} />}
            </Groups>
          </section>
        )}
        <details className="fp-val-fold" open={more || undefined}>
          <summary>Your names and your User-Agent</summary>
          <div className="fp-val-form">
            <div className="fp-val-pair">
              <div className="fp-val-field">
                <label htmlFor={`${id}-c`}>Your company</label>
                <input id={`${id}-c`} className="fp-val-input" value={text("partner_name")} maxLength={80} autoComplete="organization" onChange={(e) => change({ partner_name: e.target.value })} />
              </div>
              <div className="fp-val-field">
                <label htmlFor={`${id}-p`}>Your product</label>
                <input id={`${id}-p`} className="fp-val-input" value={text("product_name")} maxLength={120} autoComplete="off" onChange={(e) => change({ product_name: e.target.value })} />
              </div>
            </div>
            <UserAgentField value={text("user_agent")} onChange={(user_agent) => change({ user_agent })} />
            {card.user_agent && !text("user_agent").trim() && <p className="fp-val-note">{card.user_agent} stays. You can replace it here, but not take it out.</p>}
          </div>
        </details>
      </fieldset>
      <div className="fp-val-row fp-val-actions">
        <Go primary={primary} busy={saving.busy} busyLabel="Saving" disabled={wants !== null}>Show the summary</Go>
        {typed.was && <button type="button" className="fp-val-quiet" disabled={saving.busy} onClick={() => void cancel()}>Cancel</button>}
        {wants && <p className="fp-val-note">{wants}</p>}
      </div>
      <Outcome error={saving.error} />
    </form>
  );
}

function Groups({ lines, id, children }: { lines: readonly InterviewLine[]; id: string; children(line: InterviewLine): ReactNode }) {
  return grouped(lines).map(({ group, lines }, n) => (
    <div key={group ?? ""} role={group ? "group" : undefined} aria-labelledby={group ? `${id}-g${n}` : undefined}>
      {group && <h5 id={`${id}-g${n}`}>{group}</h5>}
      <ul>{lines.map((l) => <li key={l.fact_ids[0]}>{children(l)}</li>)}</ul>
    </div>
  ));
}

function Choice({ line, value, name, onChange }: { line: InterviewLine; value: InterviewChoice; name: string; onChange(value: InterviewChoice): void }) {
  return (
    <div className="fp-val-choice" role="radiogroup" aria-labelledby={`${name}-w`}>
      <div><p id={`${name}-w`}>{line.words}</p><Source line={line} /></div>
      <div className="fp-val-yesno">
        {CHOICES.map(([v, word]) => (
          <label key={v} data-on={value === v || undefined}>
            <input type="radio" name={name} checked={value === v} onChange={() => onChange(v)} />
            {word}
          </label>
        ))}
      </div>
    </div>
  );
}

/** Where a line is from: the partner's words behind a rule of their own, and what the demo shows. */
function Source({ line: { quote, source, at_s }, no = false }: { line: InterviewLine; no?: boolean }) {
  return (
    <>
      {quote && source !== "demo" && <span className="fp-val-line-said">You said: {nameText(quote)}</span>}
      {at_s !== null && <span className="fp-val-line-seen" data-against={no || undefined}>{no ? `Your video seems to show this at ${clock(at_s)}.` : `Seen at ${clock(at_s)} in your demo.`}</span>}
    </>
  );
}

const lineKey = (l: InterviewLine) => JSON.stringify([l.fact_ids, l.words, l.quote, l.at_s]);
type Text = "partner_name" | "product_name" | "description" | "track" | "user_agent";
const TEXTS: readonly string[] = ["partner_name", "product_name", "description", "user_agent"];
const LISTS = ["does", "does_not", "not_clear"] as const;

function Summary({ card, theirs, primary, again, heading, pending, onChange, onAccepted }: { card: Card; theirs: ReadonlySet<string>; primary: boolean; again(): Promise<Card>; heading: RefObject<HTMLHeadingElement | null>; pending: boolean; onChange(): void; onAccepted(pressed: boolean): void }) {
  const { view, write, editable } = usePage();
  const id = useId();
  const actions = useRef<HTMLDivElement>(null);
  const { busy, error, run, clear } = useDoing();
  const open = card.changes.length > 0 && (editable || card.state === "ready");
  // The card that the partner reads. What is on screen follows the server, but the press is only ever for a card that was in sight
  // for a moment, with the note and "New" at what is another now. As in `UnseenList`. So a double click on "Show the summary"
  // accepts nothing, and a press that was on its way when the card changed is for the one before, and is refused
  const latest = useRef(card);
  latest.current = card;
  const [begun, setBegun] = useState<Card | null>(null);
  const [before, setBefore] = useState<Card | null>(null);
  const changed = begun !== null && begun.digest !== card.digest;
  // Nothing to press for: whatever comes can be read
  if (changed && !open) setBegun(card);
  useEffect(() => {
    if (begun?.digest === card.digest) return;
    let soon = 0;
    const count = () => {
      window.clearTimeout(soon);
      if (document.visibilityState !== "visible") return;
      soon = window.setTimeout(() => {
        if (latest.current.digest !== card.digest) return; // another one by now, with a wait of its own
        // Of a double click on "Show the summary". What is selected anywhere else is the partner's own
        const marked = window.getSelection();
        if (!begun && pending && marked?.anchorNode && heading.current?.closest(".fp-val-card")?.contains(marked.anchorNode)) marked.removeAllRanges();
        setBefore((b) => b ?? begun);
        setBegun(latest.current);
      }, ON_ITS_WAY_MS);
    };
    count();
    document.addEventListener("visibilitychange", count);
    return () => {
      window.clearTimeout(soon);
      document.removeEventListener("visibilitychange", count);
    };
  }, [begun, card.digest]); // not the card: one that is read again and has nothing new does not start the wait again
  // It was accepted in another tab, or the reply to this press got lost and it is stored all the same
  const gone = !open && (pending || error !== null);
  useEffect(() => {
    if (!gone) return;
    clear();
    onAccepted(error !== null);
  }, [gone]);

  const known = before ?? (changed ? begun : null);
  const isNew = (list: (typeof LISTS)[number], l: InterviewLine) => l.fact_ids.some((f) => theirs.has(f)) || (known !== null && !known[list].some((k) => lineKey(k) === lineKey(l)));
  const isNewText = (...names: Text[]) => (names.some((n) => theirs.has(n) || (known !== null && known[n] !== card[n])) ? NEW : null);
  // Whoever accepted a card before reads only what is another now
  const some = open && card.confirmed_at !== null;
  const touched = (l: InterviewLine) => l.fact_ids.some((f) => card.changes.includes(f));
  // What nobody accepted is no answer, and after a send there is no press for it
  const lines = (list: (typeof LISTS)[number]) => card[list].filter((l) => (some ? touched(l) : open || !touched(l)));
  const says = (name: string) => !some || card.changes.includes(name);
  // The heading has the names: here only when they are what is another now
  const renamed = isNewText("product_name", "partner_name") !== null || (some && (says("product_name") || says("partner_name")));
  const accept = () => begun && run(async () => {
    try {
      await write((api, v) => api.confirmInterview(v, { digest: begun.digest, new_check: !editable }));
      onAccepted(true);
    } catch (err) {
      const other = err instanceof ApiError && err.code === CARD_CHANGED;
      if (other) await again().catch(() => {});
      // The button was off while it was busy, and that took the focus from it. Another card is to be read from its heading on
      window.setTimeout(() => {
        if (!other && focusIsFree()) actions.current?.querySelector("button")?.focus({ preventScroll: true });
        if (other && mayMove()) toTop(heading.current);
      }, 0);
      throw err;
    }
  });
  const list = (name: (typeof LISTS)[number], title: string, note?: string) => {
    const shown = lines(name);
    return shown.length > 0 && (
      <section className="fp-val-lines" aria-labelledby={`${id}-${name}`}>
        <h4 className="fp-val-ask-title" id={`${id}-${name}`}>{title}</h4>
        {note && <p className="fp-val-note">{note}</p>}
        <Groups lines={shown} id={`${id}-${name}`}>{(l) => <>{l.words}{isNew(name, l) && NEW}<Source line={l} no={name === "does_not"} /></>}</Groups>
      </section>
    );
  };
  const nos = lines("does_not");
  const token = open ? tokenIn(card) : null;
  const refused = error?.code === CARD_CHANGED;
  return (
    <>
      {refused && <Outcome error={error} />}
      {some && <p className="fp-val-note">This is what you changed. All the rest stays as you accepted it.</p>}
      {(renamed || says("track") || says("description") || (card.user_agent && says("user_agent"))) && (
        <dl className="fp-val-facts">
          {renamed && <><dt>Your names</dt><dd>{nameText(card.product_name)}, by {nameText(card.partner_name)}{isNewText("product_name", "partner_name")}</dd></>}
          {says("track") && <><dt>Type</dt><dd>{typeName(card.track)}{isNewText("track")}</dd></>}
          {says("description") && <><dt>In your words</dt><dd className="fp-val-card-words">{card.description}{isNewText("description")}</dd></>}
          {card.user_agent && says("user_agent") && <><dt>User-Agent</dt><dd className="fp-val-mono">{card.user_agent}{isNewText("user_agent")}</dd></>}
        </dl>
      )}
      {list("does", "What it does")}
      {list("does_not", !open ? "What it does not do" : nos.length === 1 ? "Just confirming: your app does not do this" : JUST_CONFIRMING)}
      {list("not_clear", "Not clear yet", "This stays open. You can say it later.")}
      {(known !== null || theirs.size > 0) && !refused && <p className="fp-val-note" role="status">This summary changed while you were here. Look at it again.</p>}
      {/* Beside the button: from here the start of the list is out of sight */}
      {!refused && <Outcome error={error} />}
      {token && <p className="fp-val-note" data-tone="warn">{token.had} what looks like a password or a token. Take it out under “Change something”, then you can accept.</p>}
      {open && !token && view.next_step.code === "send_package" && (
        <p className="fp-val-note" data-tone="warn">
          You approved a package that is not sent yet. If you accept this, that approval {card.changes.some((c) => c !== "user_agent")
            ? "ends and the package needs a new one."
            : "can end, because what your logs show counts only for the User-Agent that was searched for. The package then needs a new approval."}
        </p>
      )}
      <div className="fp-val-row fp-val-actions" ref={actions}>
        {open && !token && <Go type="button" primary={primary} busy={busy} busyLabel="Saving" onClick={() => void accept()}>{!editable ? ACCEPT_AFTER_A_SEND : card.changes.every((c) => TEXTS.includes(c)) ? ACCEPT_TEXTS : ACCEPT}</Go>}
        {token
          ? <Go type="button" primary={primary} onClick={onChange}>Change something</Go>
          : <button type="button" className="fp-val-quiet" disabled={busy} onClick={onChange}>Change something</button>}
      </div>
    </>
  );
}
