import { useState } from "react";
import { createPortal } from "react-dom";
import type { PackageView } from "../api/validations";
import { Overlay } from "../floor/Overlay";

type Page = NonNullable<PackageView["pages"]>[number];

/** The pages in the order to read them. A name this build does not know is still shown, by that name. */
const TITLE: Readonly<Record<string, string>> = {
  "read-first.html": "To read first: the evidence",
  "app-results.html": "To open after that: the app's own results",
};
const titleOf = (page: Page) => TITLE[page.entry] ?? page.entry;

/** Text from the partner, from files and from models: the frame may run nothing and reach nothing. */
const Paper = ({ page }: { page: Page }) => <iframe className="fp-val-paper" title={titleOf(page)} sandbox="" srcDoc={page.html} />;

/**
 * One page, folded or not. The frame is there only while the fold is open: Chrome keeps the frame of
 * a closed `details` where it was, and it goes on catching the presses meant for what is now there.
 * So the state is set with the press itself, not when the browser tells of the fold later.
 */
function Sheet({ page, first }: { page: Page; first: boolean }) {
  const [open, setOpen] = useState(first);
  const [whole, setWhole] = useState(false);
  return (
    <details className="fp-val-part" open={open}>
      <summary
        onClick={(e) => {
          e.preventDefault();
          setOpen(!open);
        }}
      >
        <span className="fp-val-part-title">{titleOf(page)}</span>
        <span className="fp-val-part-count">{page.entry}</span>
      </summary>
      {open && (
        <div className="fp-val-sheet">
          <Paper page={page} />
          <button type="button" className="fp-val-quiet fp-val-start" onClick={() => setWhole(true)}>Open the whole page</button>
        </div>
      )}
      {createPortal(
        <Overlay open={whole} kind="sheet" title={titleOf(page)} onClose={() => setWhole(false)}>
          {whole && <div className="fp-val-whole"><Paper page={page} /></div>}
        </Overlay>,
        document.body
      )}
    </details>
  );
}

/**
 * The very pages that are in the package (#450). An older package has none, and then nothing is said.
 * `named`: the package says that it has them, so if they are not here this version cannot make them.
 */
export function PackagePages({ pages, named }: { pages: PackageView["pages"]; named: boolean }) {
  if (!pages && !named) return null;
  return (
    <section aria-label="The pages Databricks reads">
      <p className="fp-val-ask-title">The pages Databricks reads</p>
      {pages ? (
        <>
          <p className="fp-val-note">These are in the package, exactly as here. The engineer is asked to look at the evidence first, and to open the app's results after that.</p>
          {pages.map((page, i) => <Sheet key={page.entry} page={page} first={i === 0} />)}
        </>
      ) : (
        <p className="fp-val-note">This package has pages to read, but this version of the app can no longer show them. They are in the zip, as they were when it was approved.</p>
      )}
    </section>
  );
}
