import type { Manifest } from "../api/validations";
import type { ListPart } from "./FullChecklist";
import { many } from "./PackageContents";
import { nameText } from "./words";

/** The questions from Databricks in this package that have no answer in words (#451). */
const unanswered = (m: Manifest) => (m.questions ?? []).filter((q) => q.answer === null).map((q) => `${q.title ?? "Not about one item"}: ${nameText(q.words.length > 160 ? `${q.words.slice(0, 160)}…` : q.words)}`);

/**
 * Said once, right above Approve (#443): the questions that nobody answered. It stops nothing. `assumed`: those that decide
 * what applies, which the package does not say were only assumed (#455). Their items are not on the list at the top (#567).
 */
export function NoAnswer({ manifest, assumed, onShowMore }: { manifest: Manifest; assumed: number; onShowMore(at: ListPart): void }) {
  const asked = unanswered(manifest);
  if (asked.length + assumed === 0) return null;
  return (
    <section className="fp-val-confirm" aria-label="Questions without an answer">
      {asked.length > 0 && (
        <details className="fp-val-fold">
          <summary>{many(asked.length, "copied question has", "copied questions have")} no answer yet.</summary>
          <ul className="fp-val-titles">{asked.map((t) => <li key={t}>{t}</li>)}</ul>
          <button type="button" className="fp-val-quiet" onClick={() => onShowMore("copied")}>{asked.length === 1 ? "Answer it" : "Answer them"}</button>
        </details>
      )}
      {assumed > 0 && (
        <details className="fp-val-fold">
          <summary>{many(assumed, "question has", "questions have")} no answer and {assumed === 1 ? "counts" : "count"} as a yes.</summary>
          <p className="fp-val-note">A no takes its items off your list.</p>
          <button type="button" className="fp-val-quiet" onClick={() => onShowMore("questions")}>{assumed === 1 ? "Answer it" : "Answer them"}</button>
        </details>
      )}
    </section>
  );
}
