import type { ReactNode } from "react";
import type { Fact, Manifest, Stop } from "../api/validations";
import { Said } from "./parts";
import { clock, EVIDENCE_FROM, EVIDENCE_SAYS, FILE_NAME, megabytes, STATUS, STOP, typeName } from "./words";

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

export type Part = "description" | "files" | "points" | "facts" | "items" | "told" | "withdrawn" | "details";

/** The package in the parts the screen shows, so that what changed can be named. */
const partsOf = (m: Manifest): Record<Part, unknown> => ({
  description: [m.partner_name, m.product_name, m.track, m.expectations],
  files: m.files,
  points: m.points,
  facts: m.facts,
  items: [m.score, m.items.map(({ claim: _, ...i }) => i)],
  told: m.items.map((i) => i.claim),
  withdrawn: m.removed_files,
  details: [m.cycle_number, m.checklist, m.checklist_sha256, m.commit_sha, m.app_version],
});

export function changedParts(before: Manifest, after: Manifest): Part[] {
  const [a, b] = [partsOf(before), partsOf(after)];
  return (Object.keys(a) as Part[]).filter((p) => JSON.stringify(a[p]) !== JSON.stringify(b[p]));
}

/**
 * What the zip holds that the server's view of it does not carry (#402). Said, never glossed over:
 * the owner approves the exact contents, so what cannot be shown is at least named.
 */
export function notShown(m: Manifest): string[] {
  return [
    "the ids of this validation and of this check, and whether it is a first or a repeated check",
    "which items are must-have",
    "each file's name inside the zip, and the version of the package format",
    ...(m.points.some((p) => !p.source) ? ["for each thing your demo shows, whether you or the app wrote it"] : []),
    ...(m.removed_files.some((f) => !f.contradicted) ? ["for each file you withdrew, which items it spoke against"] : []),
  ];
}

const AUTHORS = [
  { by: "agent", source: "demo" },
  { by: "partner", source: "partner" },
  { by: "either", source: null },
] as const;

function Fold({ part, title, count, changed, open = false, children }: { part: Part; title: string; count?: string; changed: readonly Part[]; open?: boolean; children: ReactNode }) {
  const isNew = changed.includes(part);
  return (
    <details className="fp-val-part" data-part={part} open={open || isNew || undefined}>
      <summary>
        <span className="fp-val-part-title">{title}</span>
        {isNew && <span className="fp-val-changed">Changed</span>}
        {count && <span className="fp-val-part-count">{count}</span>}
      </summary>
      <div className="fp-val-part-body">{children}</div>
    </details>
  );
}

const many = (n: number, one: string, more = `${one}s`) => `${n} ${n === 1 ? one : more}`;

/** What a package holds, in plain words, part by part. `changed` parts open by themselves. */
export function PackageContents({ manifest: m, facts, changed = [] }: { manifest: Manifest; facts: readonly Fact[]; changed?: readonly Part[] }) {
  const nameOf = (id: string | null) => m.files.find((f) => f.file_id === id)?.name ?? null;
  const told = m.items.filter((i) => i.claim !== null);
  const size = m.files.reduce((sum, f) => sum + f.size_bytes, 0);
  return (
    <div className="fp-val-package">
      <Fold part="description" title="Your description" count={typeName(m.track)} changed={changed} open>
        <p>{m.product_name}, by {m.partner_name}</p>
        <Said by="partner">{m.expectations}</Said>
      </Fold>
      <Fold part="files" title="Your files" count={`${many(m.files.length, "file")}, ${megabytes(size)}`} changed={changed} open>
        <ul className="fp-val-plain">{m.files.map((f) => <li key={f.file_id}>{f.name} <span className="fp-val-note">{FILE_NAME[f.kind]}, {megabytes(f.size_bytes)}</span></li>)}</ul>
      </Fold>
      <Fold part="points" title="What your demo shows" count={many(m.points.length, "point")} changed={changed}>
        {AUTHORS.map(({ by, source }) => {
          const points = m.points.filter((p) => (p.source ?? null) === source);
          return points.length > 0 && (
            <Said by={by} key={by}>
              <ul className="fp-val-plain">
                {points.map((p, i) => (
                  <li key={i}>
                    {p.title}
                    {p.detail && <span className="fp-val-seen">{p.detail}</span>}
                    <span className="fp-val-seen">{p.start_s === null ? "Not in a demo" : `At ${clock(p.start_s)}${nameOf(p.file_id) ? ` in ${nameOf(p.file_id)}` : ""}`}</span>
                  </li>
                ))}
              </ul>
            </Said>
          );
        })}
      </Fold>
      <Fold part="items" title="The checklist" count={`${many(m.items.length, "item")}, score ${m.score}`} changed={changed}>
        <p className="fp-val-note">For each item: where the evidence came from and what it says. For a demo, also the times. Not the reasoning, and no code.</p>
        <ul className="fp-val-plain">
          {m.items.map((i) => (
            <li key={i.item_id}>
              {i.title}
              <span className="fp-val-seen">{STATUS[i.status].word}</span>
              {i.evidence.map((e, n) => (
                <span className="fp-val-seen" key={n}>
                  {EVIDENCE_FROM[e.source]} {EVIDENCE_SAYS[e.answer]}
                  {nameOf(e.file_id) && ` (${nameOf(e.file_id)})`}
                  {e.moments.length > 0 && `, at ${e.moments.map((t) => (t.end_s === null ? clock(t.start_s) : `${clock(t.start_s)} to ${clock(t.end_s)}`)).join(", ")}`}.
                </span>
              ))}
            </li>
          ))}
        </ul>
      </Fold>
      <Fold part="facts" title="Your answers" count={many(m.facts.length, "answer")} changed={changed}>
        {m.facts.length === 0 ? <p className="fp-val-note">None. Every question counts as a yes.</p> : (
          <ul className="fp-val-plain">
            {m.facts.map((f) => (
              <li key={f.fact_id}>
                {facts.find((q) => q.fact_id === f.fact_id)?.question ?? f.fact_id}
                <span className="fp-val-seen">{f.value ? "Yes" : "No"}{f.reason && `. ${f.reason}`}</span>
              </li>
            ))}
          </ul>
        )}
      </Fold>
      {told.length > 0 || changed.includes("told") ? (
        <Fold part="told" title="What you told us" count={many(told.length, "item")} changed={changed}>
          <p className="fp-val-note">You told us this. Databricks will check it.</p>
          {told.map((i) => <div key={i.item_id}><p>{i.title}</p><Said by="partner">{i.claim}</Said></div>)}
        </Fold>
      ) : null}
      {m.removed_files.length > 0 || changed.includes("withdrawn") ? (
        <Fold part="withdrawn" title="Files you withdrew" count={many(m.removed_files.length, "name")} changed={changed}>
          <p className="fp-val-note">Only their names and fingerprints are sent, not the files. They are listed because something in them spoke against an item.</p>
          <ul className="fp-val-plain">{m.removed_files.map((f) => (
            <li key={f.file_id}>
              {f.name} <span className="fp-val-note">{FILE_NAME[f.kind]}, {megabytes(f.size_bytes)}</span>
              {(f.contradicted ?? []).length > 0 && (
                <span className="fp-val-seen">It spoke against: {f.contradicted!.map((id) => m.items.find((i) => i.item_id === id)?.title ?? id).join(", ")}</span>
              )}
            </li>
          ))}</ul>
        </Fold>
      ) : null}
      <Fold part="details" title="Technical details" changed={changed}>
        <dl className="fp-val-facts">
          <dt>Check number</dt><dd>{m.cycle_number}</dd>
          <dt>Checklist</dt><dd className="fp-val-mono">{m.checklist}<br />{m.checklist_sha256}</dd>
          <dt>Commit</dt><dd className="fp-val-mono">{m.commit_sha ?? "None"}</dd>
          <dt>App version</dt><dd className="fp-val-mono">{m.app_version}</dd>
          {[...m.files, ...m.removed_files].map((f) => [
            <dt key={`${f.file_id}-n`}>{f.name}</dt>,
            <dd className="fp-val-mono" key={f.file_id}>{f.file_id}<br />{f.sha256}</dd>,
          ])}
        </dl>
      </Fold>
      <div className="fp-val-notshown">
        <p>Also in the package, but not shown here:</p>
        <ul className="fp-val-plain">{notShown(m).map((n) => <li key={n}>{n}</li>)}</ul>
      </div>
    </div>
  );
}
