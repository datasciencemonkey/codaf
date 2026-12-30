import { Fragment, type ReactNode } from "react";
import type { Fact, Manifest, Stop } from "../api/validations";
import { Said } from "./parts";
import { clock, EVIDENCE_FROM, EVIDENCE_SAYS, FILE_NAME, fromCheck, looksLike, megabytes, nameText, NOT_A_FILE, placeIn, STATUS, STOP, titlesOf, typeName } from "./words";

/** Every reason nothing can be sent yet, in words. A code this build does not know is left out. */
export function Stops({ stops }: { stops: readonly string[] }) {
  const known = stops.filter((s): s is Stop => Object.hasOwn(STOP, s) && s !== "already_sent");
  if (known.length === 0) return null;
  return (
    <div>
      <p className="fp-val-ask-title">What still stops it</p>
      <ul className="fp-val-plain">{known.map((s) => <li key={s}>{STOP[s]}</li>)}</ul>
    </div>
  );
}

export type Part = "description" | "asked" | "files" | "points" | "facts" | "uncompared" | "earlier" | "items" | "told" | "withdrawn" | "details";

/** The package in the parts the screen shows, so that what changed can be named. Its pages are made from the rest, so they are in none. */
const partsOf = (m: Manifest): Record<Part, unknown> => ({
  description: [m.partner_name, m.product_name, m.track, m.expectations],
  asked: m.questions ?? [],
  files: [m.files, m.not_real ?? []],
  points: [m.points, m.left_out_points ?? [], m.points_not_answered ?? []],
  facts: m.facts,
  uncompared: m.not_compared ?? [],
  earlier: m.earlier_contradictions ?? [],
  items: [m.score, m.items.map(({ claim: _, claim_from_check: _from, ...i }) => i)],
  told: m.items.map((i) => [i.claim, i.claim_from_check]),
  withdrawn: m.removed_files,
  details: [m.validation_id, m.cycle_id, m.origin, m.format_version, m.cycle_number, m.checklist, m.checklist_sha256, m.commit_sha, m.app_version],
});

/** Without which answers are from before a change of the description. */
const unmarked = (m: Manifest): Manifest => ({ ...m, items: m.items.map((i) => ({ ...i, evidence: i.evidence.map((e) => ({ ...e, found_before_rewording: null })) })) });

export function changedParts(before: Manifest, after: Manifest): Part[] {
  // A changed description marks answers, and then only it is named. The server has the same rule (`package.changes`)
  const [a, b] = (before.expectations === after.expectations ? [before, after] : [unmarked(before), unmarked(after)]).map(partsOf);
  return (Object.keys(a) as Part[]).filter((p) => JSON.stringify(a[p]) !== JSON.stringify(b[p]));
}

/** What is new in a package besides the partner's own yes to these items (#567), and what that makes of a status (`status.py`). */
export function changedBesides(before: Manifest, after: Manifest, yes: ReadonlySet<string>): Part[] {
  const was = new Map(before.items.map((i) => [i.item_id, i]));
  const items = after.items.map((i) => {
    const old = yes.has(i.item_id) && was.get(i.item_id);
    const said = old && (old.status === "open" || old.status === "unclear" ? "claimed" : old.status);
    return old ? { ...i, status: i.status === said ? old.status : i.status, claim: old.claim, claim_from_check: old.claim_from_check } : i;
  });
  return changedParts(before, { ...after, score: before.score, items });
}

/** The parts that share one line while nothing in them changed. */
const REST: readonly Part[] = ["description", "files", "facts", "told", "details"];
/** Those that the summary names, so that they need no line of their own under it. */
const NAMED: readonly Part[] = ["asked", "uncompared", "earlier", "points", "items", "withdrawn"];

type SentPoint = Manifest["points"][number];

/** Whose words a point has. An older package, or a point answered before the app kept its own text, does not say. */
const authorOf = (p: SentPoint) => (p.source === "partner" ? "partner" : p.source === null || p.edited === null ? "either" : p.edited ? "edited" : "agent");

/** `long`: it stays closed when it changed, or it would push Approve far down after each answer (#567). The mark on its line says so. */
function Fold({ part, title, count, changed, open = false, long = false, children }: { part: Part; title: string; count?: string; changed: readonly Part[]; open?: boolean; long?: boolean; children: ReactNode }) {
  const isNew = changed.includes(part);
  return (
    <details className="fp-val-part" data-part={part} open={open || (isNew && !long) || undefined}>
      <summary>
        <span className="fp-val-part-title">{title}</span>
        {isNew && <span className="fp-val-changed">Changed</span>}
        {count && <span className="fp-val-part-count">{count}</span>}
      </summary>
      <div className="fp-val-part-body">{children}</div>
    </details>
  );
}

/** The first items by name, and the rest one press away. `brief`: many of them are only counted. */
const FIRST = 3;
export function Titles({ titles, brief = false }: { titles: readonly string[]; brief?: boolean }) {
  const all = brief && titles.length > FIRST;
  const rest = titles.slice(all ? 0 : FIRST);
  const list = (some: readonly string[]) => <ul className="fp-val-titles">{some.map((t) => <li key={t}>{t}</li>)}</ul>;
  return (
    <>
      {!all && list(titles.slice(0, FIRST))}
      {rest.length > 0 && <details className="fp-val-fold"><summary>{all ? many(rest.length, "item") : `and ${many(rest.length, "more item")}`}</summary>{list(rest)}</details>}
    </>
  );
}

const whereIs = (at: number | null, file: string | null) =>
  at === null ? (file ? `In ${file}` : "Not in a demo") : `At ${clock(at)}${file ? ` in ${file}` : ""}`;

/** Why a point the reader saw is not among the others: `answered`, and what to say about it. */
const LEFT_OUT = [
  [true, "You left these out. Databricks gets the list, with what we had written."],
  [false, "You withdrew the clip before you answered these. They are listed because other points of that clip are still here."],
  [null, "You left these out, or withdrew the clip before you answered. We did not keep which."],
] as const;

type Earlier = NonNullable<Manifest["earlier_contradictions"]>[number];

const earlierName = (e: Earlier) => (e.name ? nameText(e.name) : NOT_A_FILE[e.source]);

const timesOf = (moments: Earlier["items"][number]["moments"]) => moments.map((t) => (t.end_s === null ? clock(t.start_s) : `${clock(t.start_s)} to ${clock(t.end_s)}`)).join(", ");

export const many = (n: number, one: string, more = `${one}s`) => `${n} ${n === 1 ? one : more}`;

/**
 * What a package holds, in plain words, part by part. The pages below it say most of this again, so only what is missing is
 * open, and what changed. The line of each other part says what is in it (#512). `summed`: the summary stands above, and
 * says that already.
 */
export function PackageContents({ manifest: m, facts, summed = false, changed = [] }: { manifest: Manifest; facts: readonly Fact[]; summed?: boolean; changed?: readonly Part[] }) {
  // Every file something came from is named, and one that is not sent with it is said to be missing
  const nameOf = (id: string) => {
    const gone = m.removed_files.find((f) => f.file_id === id);
    const file = m.files.find((f) => f.file_id === id);
    return file ? nameText(file.name) : gone ? `${nameText(gone.name)}, which you withdrew` : "a file that is not in this package";
  };
  const questionOf = (id: string) => facts.find((q) => q.fact_id === id)?.question ?? id;
  const open = [...new Set(m.items.flatMap((i) => i.unanswered ?? []))];
  const uncompared = m.not_compared ?? [];
  const earlier = m.earlier_contradictions ?? [];
  const by = (author: ReturnType<typeof authorOf>) => m.points.filter((p) => authorOf(p) === author);
  const [edited, leftOut, silent] = [by("edited"), m.left_out_points ?? [], m.points_not_answered ?? []];
  const asked = leftOut.filter((p) => p.answered === false).length;
  const at = (p: { start_s: number | null; file_id: string | null; clip_withdrawn: boolean | null }) =>
    <span className="fp-val-seen">{whereIs(p.start_s, p.clip_withdrawn ? "a clip that you withdrew" : p.file_id && nameOf(p.file_id))}</span>;
  const told = m.items.filter((i) => i.claim !== null);
  const byWord = told.filter((i) => i.status === "claimed").length;
  const asking = m.questions ?? [];
  const unanswered = asking.filter((q) => q.answer === null).length;
  const found = m.items.flatMap((i) => i.evidence);
  const size = m.files.reduce((sum, f) => sum + f.size_bytes, 0);
  const askedPart = asking.length > 0 || changed.includes("asked") ? (
    <Fold part="asked" title="Questions you copied in" count={asking.length === 0 ? "nothing now" : [many(asking.length, "question"), unanswered > 0 && `${unanswered} without an answer`].filter(Boolean).join(", ")} changed={changed}>
      <p className="fp-val-note">From Databricks, as you got them. PartyFact has no link to Databricks, so the package calls them your copy.</p>
      <ul className="fp-val-plain fp-val-copies">
        {asking.map((q, i) => (
          <li key={i}>
            <p>{q.title ?? (q.item_id === null ? "Not about one item" : "An item that is no longer on the checklist")}<span className="fp-val-seen">Copied in after check {q.after_check}</span></p>
            <Said by="copied">{nameText(q.words)}</Said>
            {q.answer === null ? <p className="fp-val-note">You did not answer this in words.</p> : <Said by="partner">{q.answer}</Said>}
          </li>
        ))}
      </ul>
    </Fold>
  ) : null;
  const uncomparedPart = uncompared.length > 0 || changed.includes("uncompared") ? (
    <Fold part="uncompared" title="What was not compared" count={uncompared.length === 0 ? "nothing now" : undefined} changed={changed} open={!summed}>
      <p className="fp-val-note">This could speak for or against the items under it, but it was not compared with them.</p>
      <ul className="fp-val-plain">
        {uncompared.map((n) => (
          <li key={`${n.source}:${n.file_id}:${n.why}`}>
            <strong>{n.file_id ? nameOf(n.file_id) : NOT_A_FILE[n.source]}.</strong> {n.why}
            <Titles titles={titlesOf(n.item_ids, m.items)} brief />
          </li>
        ))}
      </ul>
    </Fold>
  ) : null;
  const earlierPart = earlier.length > 0 || changed.includes("earlier") ? (
    <Fold part="earlier" title="What spoke against an item before" count={earlier.length === 0 ? "nothing now" : many(new Set(earlier.flatMap((e) => e.items.map((i) => i.item_id))).size, "item")} changed={changed}>
      <p className="fp-val-note">This spoke against the items under it, and no longer counts.</p>
      <ul className="fp-val-plain">
        {earlier.map((e, i) => (
          <li key={i}>
            <strong>{earlierName(e)}</strong>
            {e.name && !m.files.some((f) => f.file_id === e.file_id) && " (not in this package)"}, in check {e.check_number}. {e.why}
            <Titles titles={e.items.map((item) => `${item.title ?? "An item that is no longer on the checklist"}${item.must_pass ? " (must have)" : ""}${item.moments.length > 0 ? `, at ${timesOf(item.moments)}` : ""}`)} />
          </li>
        ))}
      </ul>
    </Fold>
  ) : null;
  const itemsPart = (
    <Fold part="items" title="The checklist" count={`${many(m.items.length, "item")}, score ${m.score}`} changed={changed} long>
      <p className="fp-val-note">For each item: where the evidence came from and what it says. For a demo, also the times. Not the reasoning.</p>
      <ul className="fp-val-plain">
        {m.items.map((i) => (
          <li key={i.item_id}>
            {i.title}{i.must_pass && <strong> Must have</strong>}
            <span className="fp-val-seen">{STATUS[i.status].word}</span>
            {(i.unanswered ?? []).map((id) => <span className="fp-val-seen" key={id}>You did not answer: {questionOf(id)}</span>)}
            {i.evidence.map((e, n) => (
              <span className="fp-val-seen" key={n}>
                {EVIDENCE_FROM[e.source]} {EVIDENCE_SAYS[e.answer]}{fromCheck(e.from_check)}{e.found_before_rewording && ", found before the description was changed"}
                {e.file_id && ` (${nameOf(e.file_id)})`}
                {e.moments.length > 0 && `, at ${timesOf(e.moments)}`}.
              </span>
            ))}
          </li>
        ))}
      </ul>
    </Fold>
  );
  const withdrawnPart = m.removed_files.length > 0 || changed.includes("withdrawn") ? (
    <Fold part="withdrawn" title="Files you withdrew" count={many(m.removed_files.length, "name")} changed={changed}>
      <p className="fp-val-note">Only their names and fingerprints are sent, not the files. They are listed because something in them spoke against an item.</p>
      <ul className="fp-val-plain">{m.removed_files.map((f) => (
        <li key={f.file_id}>
          {nameText(f.name)} <span className="fp-val-note">{FILE_NAME[f.kind]}, {megabytes(f.size_bytes)}</span>
          {(f.contradicted ?? []).length > 0 && (
            <span className="fp-val-seen">It spoke against: {titlesOf(f.contradicted!, m.items).join(", ")}</span>
          )}
        </li>
      ))}</ul>
    </Fold>
  ) : null;
  const pointsPart = (
    <Fold part="points" title="What your demo shows" changed={changed}
      count={[many(m.points.length, "point"), edited.length > 0 && `${edited.length} reworded`, leftOut.length > asked && `${leftOut.length - asked} left out`, asked + silent.length > 0 && `${asked + silent.length} not answered`].filter(Boolean).join(", ")}
    >
      {(["agent", "partner", "either"] as const).map((author) => by(author).length > 0 && (
        <Fragment key={author}>
          {author === "either" && <p className="fp-val-note">We did not keep what we first wrote for these, so we cannot say if you changed the words.</p>}
          <Said by={author}>
            <ul className="fp-val-plain">
              {by(author).map((p, i) => <li key={i}>{p.title}{p.detail && <span className="fp-val-seen">{p.detail}</span>}{at(p)}</li>)}
            </ul>
          </Said>
        </Fragment>
      ))}
      {edited.length > 0 && (
        <>
          <p className="fp-val-note">You changed the words here. Databricks gets yours, and under them what we had written.</p>
          <ul className="fp-val-plain fp-val-pairs">
            {edited.map((p, i) => (
              <li key={i}>
                <Said by="partner"><p>{p.title}{p.detail && <span className="fp-val-seen">{p.detail}</span>}{at(p)}</p></Said>
                <Said by="agent"><p className="fp-val-seen">{p.read_as}</p></Said>
              </li>
            ))}
          </ul>
        </>
      )}
      {silent.length > 0 && (
        <>
          <p className="fp-val-note">Points that you did not answer. The package says: Seen by the app. The partner did not say anything about it.</p>
          <Said by="agent">
            <ul className="fp-val-plain">{silent.map((p, i) => <li key={i}>{p.read_as}{at({ ...p, clip_withdrawn: false })}</li>)}</ul>
          </Said>
        </>
      )}
      {leftOut.length > 0 && (
        <>
          {LEFT_OUT.map(([answered, note]) => {
            const some = leftOut.filter((p) => p.answered === answered);
            return some.length > 0 && (
              <Fragment key={String(answered)}>
                <p className="fp-val-note">{note}</p>
                {some.some((p) => p.read_as === null) && <p className="fp-val-note">For some we did not keep our own text, so the words can be ours or yours.</p>}
                {[true, false].map((ours) => {
                  const these = some.filter((p) => (p.read_as !== null) === ours);
                  return these.length > 0 && (
                    <Said by={ours ? "agent" : "either"} key={String(ours)}>
                      <ul className="fp-val-plain">{these.map((p, i) => <li key={i}>{p.read_as ?? p.title}{at(p)}</li>)}</ul>
                    </Said>
                  );
                })}
              </Fragment>
            );
          })}
        </>
      )}
    </Fold>
  );
  return (
    <div className="fp-val-package">
      {found.length > 0 && found.every((e) => e.from_check !== null) && <p className="fp-val-note">In this check nothing was compared again: all evidence here was found by an earlier one. The package says so too.</p>}
      {!summed && <>{askedPart}{uncomparedPart}{earlierPart}</>}
      {!summed && pointsPart}
      {!summed && <>{itemsPart}{withdrawnPart}</>}
      {/* The first page below has these words too, and none of them asks for a second look before the approval */}
      <details className="fp-val-part" open={(summed ? [...REST, ...NAMED] : REST).some((p) => changed.includes(p)) || undefined}>
        <summary>
          <span className="fp-val-part-title">{summed ? "Your checklist, files and answers" : "Your description, files and answers"}</span>
          <span className="fp-val-part-count">{[summed && m.points.length > 0 && many(m.points.length, "demo point"), summed && edited.length > 0 && `${edited.length} reworded`, byWord > 0 && `${many(byWord, "item")} by your word only`, told.length > byWord && `${many(told.length - byWord, byWord > 0 ? "more item" : "item")} in your words`, "technical details"].filter(Boolean).join(", ")}</span>
        </summary>
        <div className="fp-val-part-body">
          {summed && <>{askedPart}{uncomparedPart}{earlierPart}{pointsPart}{itemsPart}{withdrawnPart}</>}
          <Fold part="description" title="Your description" count={typeName(m.track)} changed={changed}>
            <p>{nameText(m.product_name)}, by {nameText(m.partner_name)}</p>
            <Said by="partner">{m.expectations}</Said>
          </Fold>
          <Fold part="files" title="Your files" count={`${many(m.files.length, "file")}, ${megabytes(size)}`} changed={changed}>
            <ul className="fp-val-plain">{m.files.map((f) => (
              <li key={f.file_id}>
                {nameText(f.name)} <span className="fp-val-note">{FILE_NAME[f.kind]}, {megabytes(f.size_bytes)}</span>
                {(m.not_real ?? []).filter((n) => n.file_id === f.file_id).map((n) => (
                  <span className="fp-val-seen" key={`${n.start_s}:${n.page}`}>What{placeIn(n)} looks like {looksLike(n.kinds)}: you said that it is not a real one.</span>
                ))}
              </li>
            ))}</ul>
          </Fold>
          <Fold part="facts" title="Your answers" count={many(m.facts.length, "answer")} changed={changed}>
            {m.facts.length === 0 ? <p className="fp-val-note">None. Every question counts as a yes.</p> : (
              <ul className="fp-val-plain">
                {m.facts.map((f) => (
                  <li key={f.fact_id}>
                    {questionOf(f.fact_id)}
                    <span className="fp-val-seen">{f.value ? "Yes" : "No"}{f.reason && `. ${f.reason}`}</span>
                  </li>
                ))}
              </ul>
            )}
          </Fold>
          {told.length > 0 || changed.includes("told") ? (
            <Fold part="told" title="What you told us" count={many(told.length, "item")} changed={changed}>
              {told.map((i) => <div key={i.item_id}><p>{i.title}{fromCheck(i.claim_from_check)}</p><Said by="partner">{i.claim}</Said></div>)}
            </Fold>
          ) : null}
          <Fold part="details" title="Technical details" changed={changed}>
            <dl className="fp-val-facts">
              {/* Why a check is repeated is not the partner's to be told, so only that it is */}
              <dt>Check</dt><dd>Number {m.cycle_number}{m.origin && `. ${m.origin === "first" ? "First check" : "Repeated check"}`}</dd>
              {m.validation_id && <><dt>Validation id</dt><dd className="fp-val-mono">{m.validation_id}</dd></>}
              {m.cycle_id && <><dt>Check id</dt><dd className="fp-val-mono">{m.cycle_id}</dd></>}
              {m.format_version && <><dt>Package format</dt><dd className="fp-val-mono">{m.format_version}</dd></>}
              <dt>Checklist</dt><dd className="fp-val-mono">{m.checklist}<br />{m.checklist_sha256}</dd>
              <dt>Commit</dt><dd className="fp-val-mono">{m.commit_sha ?? "None"}</dd>
              <dt>App version</dt><dd className="fp-val-mono">{m.app_version}</dd>
              {m.pages && <><dt>Pages</dt><dd className="fp-val-mono">Layout {m.pages.layout}{m.pages.files.map((p) => <Fragment key={p.entry}><br />{p.entry}<br />{p.sha256}</Fragment>)}</dd></>}
              {[...m.files, ...m.removed_files].map((f) => (
                <Fragment key={f.file_id}>
                  <dt>{nameText(f.name)}</dt>
                  <dd className="fp-val-mono">{f.entry ? <>{nameText(f.entry)}<br /></> : null}{f.file_id}<br />{f.sha256}</dd>
                </Fragment>
              ))}
              {earlier.filter((e) => e.commit_sha || e.sha256).map((e, i) => (
                <Fragment key={i}>
                  <dt>{earlierName(e)}, in check {e.check_number}</dt>
                  <dd className="fp-val-mono">{e.file_id && <>{e.file_id}<br /></>}{e.commit_sha ?? e.sha256}</dd>
                </Fragment>
              ))}
            </dl>
            <details className="fp-val-fold">
              <summary>Ids of the items and questions</summary>
              <dl className="fp-val-facts">
                {[...earlier.flatMap((e) => e.items), ...asking.flatMap((q) => (q.item_id === null ? [] : [{ item_id: q.item_id, title: q.title }]))].filter((i, n, all) => !m.items.some((now) => now.item_id === i.item_id) && all.findIndex((x) => x.item_id === i.item_id) === n)
                  .map((i) => <Fragment key={i.item_id}><dt>{i.title ?? "An item of an earlier checklist"}</dt><dd className="fp-val-mono">{i.item_id}</dd></Fragment>)}
                {m.items.map((i) => <Fragment key={i.item_id}><dt>{i.title}</dt><dd className="fp-val-mono">{i.item_id}</dd></Fragment>)}
                {m.facts.map((f) => <Fragment key={f.fact_id}><dt>{facts.find((q) => q.fact_id === f.fact_id)?.question ?? "Question"}</dt><dd className="fp-val-mono">{f.fact_id}</dd></Fragment>)}
                {open.map((id) => <Fragment key={id}><dt>{questionOf(id)}</dt><dd className="fp-val-mono">{id}</dd></Fragment>)}
              </dl>
            </details>
          </Fold>
        </div>
      </details>
    </div>
  );
}
