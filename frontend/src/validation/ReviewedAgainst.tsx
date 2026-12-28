import type { PartnerType } from "../api/validations";
import { FRAMEWORK, FRAMEWORK_PAGE, NEEDS_REVIEWS_PAGE, reviewedAgainst, REVIEWS_PAGE } from "./framework";

const Page = ({ href, name }: { href: string; name: string }) => (
  <a className="fp-link" href={href} target="_blank" rel="noreferrer">{name}<span className="fp-visually-hidden"> (opens in a new tab)</span></a>
);

/** What the partner is measured against (#449): told, with its public page, and nothing to agree to. */
export function ReviewedAgainst({ type }: { type: PartnerType | null }) {
  const [before, after] = reviewedAgainst(type).split(FRAMEWORK);
  const reviews = type && NEEDS_REVIEWS_PAGE[type];
  return (
    <p className="fp-val-basis">
      {before}
      <Page href={FRAMEWORK_PAGE} name={FRAMEWORK} />
      {after}
      {reviews && <> <Page href={REVIEWS_PAGE} name={reviews} /></>}
    </p>
  );
}
