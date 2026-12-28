import type { PartnerType } from "../api/validations";
import { FRAMEWORK, FRAMEWORK_PAGE, reviewedAgainst } from "./framework";

/** What the partner is measured against (#449): told, with its public page, and nothing to agree to. */
export function ReviewedAgainst({ type }: { type: PartnerType | null }) {
  const [before, after] = reviewedAgainst(type).split(FRAMEWORK);
  return (
    <p className="fp-val-basis">
      {before}
      <a className="fp-link" href={FRAMEWORK_PAGE} target="_blank" rel="noreferrer">{FRAMEWORK}<span className="fp-visually-hidden"> (opens in a new tab)</span></a>
      {after}
    </p>
  );
}
