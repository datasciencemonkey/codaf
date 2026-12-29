import type { PackageView } from "../api/validations";
import { nameText } from "./words";

type Rows = NonNullable<PackageView["summary"]>;
type Part = Rows[number]["lines"][number]["parts"][number];

/** A name or somebody's words within a sentence: always text, and it does not move what is around it. */
const Words = ({ parts }: { parts: readonly Part[] }) =>
  parts.map((p, i) => (p.kind === "name" ? <bdi key={i}>{nameText(p.text)}</bdi> : p.kind === "strong" ? <strong key={i}>{p.text}</strong> : p.text));

function Line({ line }: { line: Rows[number]["lines"][number] }) {
  const list = line.under.length > 0 && <ul className="fp-val-titles">{line.under.map((parts, i) => <li key={i}><Words parts={parts} /></li>)}</ul>;
  return (
    <>
      {line.parts.length > 0 && <p><Words parts={line.parts} /></p>}
      {line.fold ? <details className="fp-val-fold"><summary>{line.fold}</summary>{list}</details> : list}
    </>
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
      <p className="fp-val-note">This is on top of the first page in your package, word for word. “The partner” is you.</p>
      <dl>
        {rows.map((row) => (
          <div key={row.title}>
            <dt>{row.title}</dt>
            <dd>{row.lines.map((line, i) => <Line key={i} line={line} />)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
