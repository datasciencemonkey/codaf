import { useId, useState } from "react";
import type { ValidationView } from "../api/validations";
import { CheckAgain, waysFor } from "./Item";
import { usePage } from "./page";
import { Copy, Panel } from "./parts";
import { asksToCheck, atAbout, comparisonPaused, gapsOf, logsHeldFor, namesCheck, waitsOf } from "./waits";

/** How far the comparison is. The numbers are in the words beside it, so the bar has them only for assistive technology. */
export function ComparisonBar({ comparison, paused }: { comparison: NonNullable<ValidationView["comparison"]>; paused: boolean }) {
  const { items_compared: done, items_to_compare: total } = comparison;
  return (
    <div className="fp-val-meter" role="progressbar" aria-label={paused ? "Comparing your evidence, paused" : "Comparing your evidence"} aria-valuemin={0} aria-valuemax={total} aria-valuenow={done} aria-valuetext={`${done} of ${total} items done`}>
      <span className="fp-val-meter-fill" style={{ transform: `scaleX(${total > 0 ? Math.min(1, done / total) : 0})` }} />
    </div>
  );
}

/** What to ask an admin for: a sentence, or the exact SQL. */
export function AskAdmin({ needs }: { needs: readonly string[] }) {
  return needs.map((text) => (
    <div className="fp-val-code" key={text}>
      <div className="fp-val-row">
        <p className="fp-val-code-title">What to ask an admin for</p>
        <Copy text={text} label="Copy it" />
      </div>
      <div className="fp-val-message fp-val-needs fp-val-mono" tabIndex={0} role="group" aria-label="What to ask an admin for">{text}</div>
    </div>
  ));
}

/** One reason and its items, folded: the checklist below is the list to work through. */
function Unchecked({ what, why, titles }: { what?: string; why: string; titles: readonly string[] }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  // With evidence that was not compared, the step has said how many
  const count = what ? "the items" : titles.length === 1 ? "1 item" : `${titles.length} items`;
  return (
    <li>
      <div className="fp-val-unchecked">
        <span>{what && <strong>{what}. </strong>}{why}</span>
        <button type="button" className="fp-text-btn" aria-expanded={open} aria-controls={id} aria-label={what && `${open ? "Hide" : "Show"} ${count}: ${what}`} onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"} {count}</button>
      </div>
      <ul className="fp-val-plain fp-val-note" id={id} hidden={!open}>{titles.map((t) => <li key={t}>{t}</li>)}</ul>
    </li>
  );
}

/** What goes on or waits behind the next step, and only what the step does not say itself. */
export function ChecksPanel({ part }: { part: "show" | "prove" }) {
  const { view, editable } = usePage();
  if (!editable) return null;
  const { code } = view.next_step;
  const { retries, logsAt, needs, unchecked } = waitsOf(view, part);
  const item = view.items.find((i) => i.item_id === view.next_step.item_id);
  // With the logs open in the step, that is where it says when they are searched again
  const logsInStep = item !== undefined && waysFor(view, item)[0] === "log";
  const logsButton = logsInStep && view.user_agent_product !== null && !logsHeldFor(view, item);
  const quietUntil = logsInStep ? null : logsAt;
  const paused = comparisonPaused(view);
  const comparison = part === "prove" && code !== "wait_for_checks" ? view.comparison : null;
  const inStep = asksToCheck(view);
  const asks = inStep ? [] : needs;
  const gaps = part === "prove" ? gapsOf(view) : [];
  if (!comparison && gaps.length === 0 && retries.length === 0 && !quietUntil && asks.length === 0 && unchecked.length === 0) return null;
  const count = unchecked.reduce((sum, u) => sum + u.titles.length, 0);
  return (
    <Panel title="Your checks">
      {comparison && (
        <>
          <p className="fp-val-note">{paused ? "Comparing your evidence with the checklist is paused." : "Your evidence is being compared with the checklist."} {comparison.items_compared} of {comparison.items_to_compare} items done.</p>
          <ComparisonBar comparison={comparison} paused={paused} />
        </>
      )}
      {retries.map(({ what, at }) => <p className="fp-val-note" key={what}>{what} The app tries again by itself {atAbout(at)}.</p>)}
      {quietUntil && <p className="fp-val-note">There is nothing from your product in the logs yet. The app looks again {atAbout(quietUntil)}.</p>}
      {asks.length > 0 && (
        <>
          <p>A check needs access that you do not have. Ask an admin for it, then check again.</p>
          <AskAdmin needs={asks} />
        </>
      )}
      {gaps.length > 0 && (
        <div className="fp-val-plain">
          <p>Not compared with every item it could speak for or against:</p>
          <ul className="fp-val-plain">{gaps.map(({ key, ...gap }) => <Unchecked key={key} {...gap} />)}</ul>
        </div>
      )}
      {/* "Check again" in the step, or "Check my logs" there, starts the same check */}
      {(asks.length > 0 || gaps.length > 0 || namesCheck(view)) && !inStep && !logsButton && <CheckAgain primary={false} />}
      {count > 0 && (
        <div className="fp-val-plain">
          <p>{count === 1 ? "One item could not be checked in your logs:" : `${count} items could not be checked in your logs:`}</p>
          <ul className="fp-val-plain">{unchecked.map((u) => <Unchecked key={u.why} {...u} />)}</ul>
        </div>
      )}
    </Panel>
  );
}
