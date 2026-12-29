import { Fragment, useId, useState } from "react";
import type { PackageView } from "../api/validations";

type Rows = NonNullable<PackageView["summary"]>;
type Part = Rows[number]["lines"][number]["parts"][number];

/**
 * What the partner wrote or named is in a box, as on the page: whatever it says, it cannot read as the app's words.
 * The server has already shown what would hide in a text as its code, so that both places have the same.
 */
const Words = ({ parts }: { parts: readonly Part[] }) =>
  parts.map((p, i) => (p.kind === "said" ? <q key={i}><bdi>{p.text}</bdi></q> : p.kind === "name" ? <bdi key={i}>{p.text}</bdi> : p.kind === "strong" ? <strong key={i}>{p.text}</strong> : p.text));

/** The entries of a list: also those that the server put behind "and 2 more", in the line after it. */
const listed = (lines: Rows[number]["lines"], i: number) => lines[i].under.length + (lines[i + 1]?.parts.length === 0 && lines[i + 1].fold ? lines[i + 1].under.length : 0);

/**
 * Closed, a row shows the sentence of each list with its number, or its first sentence, on one line each (#512). The words are
 * the server's, all of them and in its order, also while they are folded.
 */
function Row({ row: { title, lines } }: { row: Rows[number] }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const heads = lines.map((l) => l.parts.length > 0 && l.under.length > 0 && !l.fold);
  const shown = (i: number) => (heads.includes(true) ? heads[i] : i === 0);
  const brief = lines.length === 1 && !heads[0] && lines[0].parts.reduce((sum, p) => sum + p.text.length, 0) < 20;
  return (
    <div data-closed={(!open && !brief) || undefined} data-beside={(!open && heads.filter(Boolean).length < 2) || undefined}>
      <dt>{brief ? title : <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>{title}</button>}</dt>
      <dd id={id}>
        {lines.map((line, i) => {
          const list = line.under.length > 0 && <ul className="fp-val-titles" hidden={!open && !line.fold}>{line.under.map((parts, n) => <li key={n}><Words parts={parts} /></li>)}</ul>;
          return (
            <Fragment key={i}>
              {line.parts.length > 0 && (
                <p hidden={!open && !shown(i)} data-count={!open && heads[i] ? listed(lines, i) : undefined}><span><Words parts={line.parts} /></span></p>
              )}
              {line.fold ? <details className="fp-val-fold" hidden={!open}><summary>{line.fold}</summary>{list}</details> : list}
            </Fragment>
          );
        })}
      </dd>
    </div>
  );
}

/**
 * What is on top of the first page that Databricks reads (#508). The server makes the rows once, for
 * that page and for here, so the owner approves the very words. Do not reword or leave out any.
 */
export function PackageSummary({ rows }: { rows: PackageView["summary"] }) {
  if (!rows) return null;
  return (
    <section className="fp-val-first" aria-label="What Databricks reads first">
      <p className="fp-val-ask-title">What Databricks reads first</p>
      <p className="fp-val-note">Word for word from your package. “The partner” is you. What is in a <q>box</q> is yours.</p>
      <dl>
        {rows.map((row) => <Row key={row.title} row={row} />)}
      </dl>
    </section>
  );
}
