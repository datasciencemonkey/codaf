import type { PackageView } from "../api/validations";
import type { Part } from "./PackageContents";

/** Where the page shows each field of the manifest, and what that part is called there. */
const DETAILS = ["details", "Technical details"] as const;
const PART: Readonly<Record<string, readonly [Part | null, string]>> = {
  expectations: ["description", "Your description"], partner_name: ["description", "Your description"], product_name: ["description", "Your description"],
  track: ["description", "Your description"], files: ["files", "Your files"], partner_says_not_real: ["files", "Your files"], points: ["points", "What your demo shows"], left_out_points: ["points", "What your demo shows"], points_not_answered: ["points", "What your demo shows"],
  facts: ["facts", "Your answers"], items: ["items", "The checklist"], score: ["items", "The checklist"], claims: ["told", "What you told us"],
  questions_copied_by_partner: ["asked", "Questions you copied in"],
  withdrawn_files: ["withdrawn", "Files you withdrew"], earlier_contradictions: ["earlier", "What spoke against an item before"],
  not_compared: ["uncompared", "What was not compared"], pages: [null, "The pages Databricks reads"],
};
type Ended = NonNullable<PackageView["approval_ended"]>;

const partOf = (field: string) => (Object.hasOwn(PART, field) ? PART[field] : DETAILS);

/** The parts to open and mark, because they are not as they were approved. */
export const partsSince = (ended: PackageView["approval_ended"]): Part[] =>
  [...new Set((ended?.changes ?? []).flatMap((c) => partOf(c.field)[0] ?? []))];

/**
 * Why the package needs an approval again (#485): other contents, or another outbox. An update alone never ends one, and it is only
 * blamed for what the server knows that an update did.
 */
export function ApprovalEnded({ ended, version }: { ended: Ended; version: string }) {
  const names = (byUpdate: boolean) => [...new Set(ended.changes.filter((c) => c.by_update === byUpdate && !c.hides_secret).map((c) => partOf(c.field)[1]))];
  const hidden = [...new Set(ended.changes.filter((c) => c.hides_secret).map((c) => partOf(c.field)[1]))];
  const [updated, other] = [names(true), names(false)];
  return (
    <div className="fp-val-ended" role="status">
      <p>You approved this package before, and it was not sent. {ended.changes.length > 0 ? "It is different now, so it" : "It"} needs your approval again.</p>
      {ended.outbox_changed && <p className="fp-val-note">The volume for approved packages is another one now, and the last try to send may have left the package in the old one.{ended.changes.length === 0 && " What is in the package is the same."}</p>}
      {updated.length > 0 && <p className="fp-val-note">An update of the app changed what these parts hold. You changed nothing there: {updated.join(", ")}.</p>}
      {hidden.length > 0 && <p className="fp-val-note">The app now hides what looks like a password or a token in the words it had written itself, under {hidden.join(", ")}. You changed nothing there.</p>}
      {other.length > 0 && (
        <p className="fp-val-note">
          Not as you approved it: {other.join(", ")}.
          {ended.app_version !== version && ` The app was also updated since, from version ${ended.app_version} to ${version}, and that can be a reason too.`}
        </p>
      )}
    </div>
  );
}
