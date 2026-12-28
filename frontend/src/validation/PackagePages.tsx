import type { PackageView } from "../api/validations";

/** The pages in the order to read them. A name this build does not know is still shown, by that name. */
const TITLE: Readonly<Record<string, string>> = {
  "read-first.html": "To read first: the evidence",
  "app-results.html": "To open after that: the app's own results",
};

/**
 * The very pages that are in the package (#450). They hold text from the partner, from files and from
 * models, so each is in a frame that may do nothing: no script, no form, no link out, no access to
 * this app. An older package has none, and then nothing is said.
 */
export function PackagePages({ pages }: { pages: PackageView["pages"] }) {
  if (!pages) return null;
  return (
    <section aria-label="The pages Databricks reads">
      <p className="fp-val-ask-title">The pages Databricks reads</p>
      <p className="fp-val-note">These are in the package, exactly as here. The engineer is asked to look at the evidence first, and to open the app's results after that.</p>
      {pages.map((page, i) => (
        <details key={page.entry} className="fp-val-part" open={i === 0}>
          <summary>
            <span className="fp-val-part-title">{TITLE[page.entry] ?? page.entry}</span>
            <span className="fp-val-part-count">{page.entry}</span>
          </summary>
          <iframe className="fp-val-paper" title={TITLE[page.entry] ?? page.entry} sandbox="" srcDoc={page.html} />
        </details>
      ))}
    </section>
  );
}
