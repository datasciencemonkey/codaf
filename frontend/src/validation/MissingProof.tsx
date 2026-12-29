import type { Manifest } from "../api/validations";
import type { ListPart } from "./FullChecklist";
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
 * Said once, right above Approve (#443), about the package on screen: what is not shown yet, in one line, and the rest a press
 * away. It stops nothing. `ready`: nothing else stops it either. `assumed`: the questions nobody answered, which the package does not say were only assumed (#455).
 */
export function MissingProof({ manifest, assumed, ready, onShowMore }: { manifest: Manifest; assumed: number; ready: boolean; onShowMore(at: ListPart): void }) {
  const { none, claimed } = missingProof(manifest.items);
  const asked = unanswered(manifest);
  const more = none.length + claimed.length;
  if (more + asked.length + assumed === 0) return null;
  const guess = `${many(assumed, "question has", "questions have")} no answer and ${assumed === 1 ? "counts" : "count"} as a yes.`;
  return (
    <section className="fp-val-confirm" aria-label="What would help most">
      {asked.length > 0 && (
        <details className="fp-val-fold">
          <summary>{many(asked.length, "copied question has", "copied questions have")} no answer yet.</summary>
          <ul className="fp-val-titles">{asked.map((t) => <li key={t}>{t}</li>)}</ul>
          <button type="button" className="fp-val-quiet" onClick={() => onShowMore("copied")}>{asked.length === 1 ? "Answer it" : "Answer them"}</button>
        </details>
      )}
      {more + assumed > 0 && (
        <details className="fp-val-fold">
          <summary>{ready && "You can send this as it is. "}{more > 0 ? `${many(more, "must-have is", "must-haves are")} not shown yet.` : guess}</summary>
          {none.length > 0 && <ul className="fp-val-titles">{none.map((t) => <li key={t}>{t}</li>)}</ul>}
          {claimed.length > 0 && <p className="fp-val-note">Only your word so far:</p>}
          {claimed.length > 0 && <ul className="fp-val-titles">{claimed.map((t) => <li key={t}>{t}</li>)}</ul>}
          {assumed > 0 && <p className="fp-val-note">{more > 0 && `${guess} `}A no takes its items off your list.</p>}
          <button type="button" className="fp-val-quiet" onClick={() => onShowMore("items")}>Show more first</button>
        </details>
      )}
    </section>
  );
}
