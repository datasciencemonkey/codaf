import type { Manifest } from "../api/validations";
import { many, Titles } from "./PackageContents";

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
  if (none.length + claimed.length === 0) return null;
  return (
    <section className="fp-val-confirm" aria-label="Must-haves without evidence">
      {none.length > 0 && (
        <div>
          <p>{many(none.length, "must-have has", "must-haves have")} no evidence.</p>
          <Titles titles={none} />
        </div>
      )}
      {claimed.length > 0 && (
        <div>
          <p>{many(claimed.length, "must-have has", "must-haves have")} only your word. Databricks will check {claimed.length === 1 ? "it" : "them"}.</p>
          <Titles titles={claimed} />
        </div>
      )}
      <p className="fp-val-note">You can approve and send without more. Databricks will see this too.</p>
      <button type="button" className="fp-val-quiet fp-val-start" onClick={onShowMore}>Show more first</button>
    </section>
  );
}
