import type { ValidationView } from "../api/validations";
import { usePage } from "./page";
import type { Left } from "./unsaved";

/** What was written for, or null when nobody can write there now. */
function aboutOf(left: Left, view: ValidationView): { what: string; open: boolean } {
  const { place, chose } = left;
  if (chose) return { what: `“${chose.question}”`, open: true };
  switch (place?.kind) {
    case "item": {
      const item = view.items.find((i) => i.item_id === place.item);
      return { what: item ? `“${item.title}”` : "an item that is no longer on the checklist", open: item !== undefined && !["not_applicable", "databricks"].includes(item.status) };
    }
    case "describe":
      return { what: "what your product does", open: true };
    case "share":
      return { what: place.way === "repo" ? "your code" : "your logs", open: place.way === "log" || view.cycle.repo === null };
    case "answer":
      return { what: "a question you copied in", open: view.questions?.some((q) => q.question_id === place.question) ?? false };
    case "pasted":
      return { what: "a question from Databricks", open: view.last_sent_check !== null };
    default:
      return { what: "a moment of your demo", open: place?.kind === "moment" && view.points.some((p) => p.point_id === place.point && p.state !== "dismissed" && !p.clip_withdrawn) };
  }
}

/**
 * One line under the stages for what is not saved and no longer on screen (#511): what it is for, the way back to it, and a way
 * to be rid of it. It stands above the step, so also above Approve.
 */
export function UnsavedLine({ left, onGo }: { left: readonly Left[]; onGo(left: Left): void }) {
  const { view, editable } = usePage();
  if (left.length === 0) return null;
  const abouts = left.map((l) => aboutOf(l, view));
  // After a send only a new question can be written, and that is no part of what was sent
  const pasted = (l: Left) => l.place?.kind === "pasted";
  const back = abouts.findIndex((a, i) => a.open && (editable || pasted(left[i])));
  const [{ chose }] = left;
  const said = left.length > 1
    ? `You did not save what you wrote or chose for ${abouts.slice(0, 2).map((a) => a.what).join(left.length > 2 ? ", " : " and ")}${left.length > 2 ? ` and ${left.length - 2} more` : ""}.`
    : left[0].place?.kind === "describe" ? "You changed what your product does and did not accept it yet."
    : chose ? `You chose ${chose.value ? "Yes" : "No"} for ${abouts[0].what} and did not save it.`
    : `You wrote something for ${abouts[0].what} and did not save it.`;
  return (
    <p className="fp-toast fp-val-toast fp-val-unsaved" data-tone="warn" role="status">
      <span>{said}{!editable && !left.every(pasted) && " It is not in your package."}</span>
      {back >= 0 && <button type="button" className="fp-text-btn" onClick={() => onGo(left[back])}>Go to it</button>}
      <button type="button" className="fp-text-btn" onClick={() => left.forEach((l) => l.forget())}>{left.length > 1 ? "Leave them" : "Leave it"}</button>
    </p>
  );
}
