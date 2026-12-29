import { useState } from "react";
import { createPortal } from "react-dom";
import type { PackageView } from "../api/validations";
import { Overlay } from "../floor/Overlay";

type Page = NonNullable<PackageView["pages"]>[number];

/** The pages in the order to read them. A name this build does not know is still shown, by that name. */
const TITLE: Readonly<Record<string, string>> = {
  "read-first.html": "To read first: the evidence",
  "app-results.html": "After that: the app's own results",
};
const titleOf = (page: Page) => TITLE[page.entry] ?? page.entry;

/** Text from the partner, from files and from models: the frame may run nothing and reach nothing. */
const Paper = ({ page, glimpse = false }: { page: Page; glimpse?: boolean }) => <iframe className="fp-val-paper" tabIndex={glimpse ? -1 : undefined} title={titleOf(page)} sandbox="" srcDoc={page.html} />;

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
      </summary>
      {open && (
        <div className="fp-val-sheet" data-first={first || undefined}>
          {/* Only to look at: a press in the moment of a scroll would land in it, and not on Approve */}
          <Paper page={page} glimpse />
          <div className="fp-val-row">
            <button type="button" className="fp-val-quiet" onClick={() => setWhole(true)}>Read the whole page</button>
            <p className="fp-val-note">This is only its start.</p>
          </div>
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
export function PackagePages({ pages, named, sent = false }: { pages: PackageView["pages"]; named: boolean; sent?: boolean }) {
  if (!pages && !named) return null;
  return (
    <section aria-label="The pages Databricks reads">
      <p className="fp-val-ask-title">The pages Databricks reads{pages && (sent ? ", as sent" : ", as they will be sent")}</p>
      {pages ? (
        <>
          {pages.map((page, i) => <Sheet key={page.entry} page={page} first={i === 0} />)}
        </>
      ) : (
        <p className="fp-val-note">This package has pages to read, but this version of the app can no longer show them. They are in the zip, as they were when it was approved.</p>
      )}
    </section>
  );
}
