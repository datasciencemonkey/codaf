import type { ChecklistItem, ValidationView } from "../api/validations";
import { either, nameText, SOURCE } from "./words";

/** The message to a colleague about one item (#379). They need no account: they send a file or an answer back. */
export function askMessage(view: ValidationView, item: ChecklistItem): string {
  const ways = item.unmet.map((group) => either(group.map((s) => SOURCE[s])));
  return [
    `Hi, we are preparing ${nameText(view.product_name)} for the Databricks partner review, and I need your help with one item: ${item.title}.`,
    `What is needed: ${item.ask}`,
    `Why: ${item.why}`,
    ...(ways.length ? [`It can be shown with ${ways.join(", and with ")}.`] : []),
    `The requirement: ${item.source_url}`,
    "Please send me the file, or a short answer in your own words that I can pass on.",
  ].join("\n\n");
}

const FROM = "\n\nSupplied by ";

/** Who supplied an answer or a file is kept as the last line of the partner's own words. */
export const withSupplier = (words: string, from: string) => words.trim() + (from.trim() ? `${FROM}${from.trim().replace(/\.+$/, "")}.` : "");

export function splitSupplier(words: string): { words: string; from: string } {
  const at = words.lastIndexOf(FROM);
  if (at < 0 || words.slice(at + FROM.length).includes("\n")) return { words, from: "" };
  return { words: words.slice(0, at), from: words.slice(at + FROM.length).replace(/\.$/, "") };
}
