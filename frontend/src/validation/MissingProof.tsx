import type { Manifest } from "../api/validations";
import { many } from "./PackageContents";
import { nameText } from "./words";

/** The questions from Databricks in this package that have no answer in words (#451). */
const unanswered = (m: Manifest) => (m.questions ?? []).filter((q) => q.answer === null).map((q) => `${q.title ?? "Not about one item"}: ${nameText(q.words.length > 160 ? `${q.words.slice(0, 160)}…` : q.words)}`);

/** The must-have items of this package that nothing shows: looked for or not, and only claimed. */
export function missingProof(items: Manifest["items"]) {
  const titles = (...statuses: Manifest["items"][number]["status"][]) => items.filter((i) => i.must_pass && statuses.includes(i.status)).map((i) => i.title);
  return { none: titles("open", "unclear"), claimed: titles("claimed") };
}

/**
 * Said right above Approve (#443), about the package on screen: the checklist's own part is closed,
 * and this is the last moment to add something. It stops nothing.
 */
export function MissingProof({ manifest, onShowMore }: { manifest: Manifest; onShowMore(): void }) {
  const { none, claimed } = missingProof(manifest.items);
  const asked = unanswered(manifest);
  if (none.length + claimed.length + asked.length === 0) return null;
  return (
    <section className="fp-val-confirm" aria-label={none.length + claimed.length > 0 ? "Must-haves without evidence" : "Questions without an answer"}>
      {asked.length > 0 && (
        <details className="fp-val-fold">
          <summary>{many(asked.length, "question that you copied in has", "questions that you copied in have")} no answer yet. You can answer under Prove.</summary>
          <ul className="fp-val-titles">{asked.map((t) => <li key={t}>{t}</li>)}</ul>
        </details>
      )}
      {none.length > 0 && (
        <details className="fp-val-fold">
          <summary>{many(none.length, "must-have has", "must-haves have")} no evidence. Databricks sees this too.</summary>
          <ul className="fp-val-titles">{none.map((t) => <li key={t}>{t}</li>)}</ul>
        </details>
      )}
      {claimed.length > 0 && (
        <details className="fp-val-fold">
          <summary>{many(claimed.length, "must-have has", "must-haves have")} only your word. Databricks will check {claimed.length === 1 ? "it" : "them"}.</summary>
          <ul className="fp-val-titles">{claimed.map((t) => <li key={t}>{t}</li>)}</ul>
        </details>
      )}
      <div className="fp-val-row">
        <button type="button" className="fp-val-quiet" onClick={onShowMore}>Show more first</button>
        <p className="fp-val-note">This stops nothing.</p>
      </div>
    </section>
  );
}
