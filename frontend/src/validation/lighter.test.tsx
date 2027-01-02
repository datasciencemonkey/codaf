import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { noEvidence, type FakeValidation } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";
import { PackageContents } from "./PackageContents";

// The ending says each thing once (#512): what is folded has a line that names it, and only what is
// missing or changed is open besides the real page.

function open(id: string, scenario: "validations" | "validationWaits" = "validations", change: (v: FakeValidation) => void = () => {}) {
  const api = createFakeApi(scenario);
  change(api.fake.world.validations.list.find((x) => x.id === id)!);
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  return api;
}
const click = (el: HTMLElement) => act(async () => fireEvent.click(el));

/** What can be read without opening anything, one line for each block. */
function read(el: Element): string {
  if (el.matches("[hidden], .fp-visually-hidden, iframe, script, style")) return "";
  const closed = el.tagName === "DETAILS" && !el.hasAttribute("open");
  const inside = [...el.childNodes].map((n) => (n instanceof Element ? (closed && n.tagName !== "SUMMARY" ? "" : read(n)) : (n.textContent ?? ""))).join("");
  return /^(?:P|LI|DIV|H\d|SUMMARY|BUTTON|LABEL|DT|DD|SECTION|UL|DETAILS)$/.test(el.tagName) ? `\n${inside}\n` : inside;
}
const main = () => read(screen.getByRole("main"));
const twice = () => {
  const said = main().split(/(?<=[.?!])\s+|\n/).map((s) => s.trim()).filter((s) => /[.?!]$/.test(s) && s.includes(" "));
  return [...new Set(said.filter((s, i) => said.indexOf(s) !== i))].filter((s) => s !== "Good to have."); // a label of one shot
};

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

it("names on one line each what a partner must know before approving, and says no sentence twice", async () => {
  open("gapPackage", "validationWaits", (v) => {
    v.evidence["connected.docs"] = [noEvidence({ source: "partner", words: "We have them." })];
    v.lastSent = 1;
    v.questions = [{ question_id: "q", item_id: null, title: null, words: "Which regions?", answer: "All.", after_check: 1 }];
  });
  await screen.findByRole("button", { name: "Approve this package" });
  const lines = [...document.querySelectorAll(".fp-val-package > details")].map((d) => [d.querySelector("summary")!.textContent, d.hasAttribute("open")]);
  expect(lines).toEqual([["Your checklist, files and answers4 demo points, 1 reworded, 1 item by your word only, 1 more item in your words, technical details", false]]);
  // The summary above has the rest: each row on one line, and a press away
  const summary = within(screen.getByRole("region", { name: "What Databricks reads first" }));
  const row = (name: string) => summary.getByText(name).closest("dl > div")!;
  expect(read(row("Not compared by the app"))).toContain("acme-sync-demo.mp4");
  const must = row("To go through with the partner");
  expect(must.querySelector("p")!.dataset.count).toBe(String(must.querySelectorAll("li").length));
  expect(read(must)).not.toContain(must.querySelector("li")!.textContent!);
  await click(summary.getByRole("button", { name: "To go through with the partner" }));
  expect(read(must)).toContain(must.querySelector("li")!.textContent!);
  await click(summary.getByRole("button", { name: "To go through with the partner" }));
  expect(document.querySelectorAll("iframe")).toHaveLength(1);
  expect(twice()).toEqual([]);
});

it.each(["review", "approved", "sent", "record"])("says no sentence twice: %s", async (id) => {
  open(id);
  await screen.findByRole("region", { name: /^(Read exactly|Send the package|Your package was|Upload a recording)/ });
  if (id === "record") await screen.findByRole("heading", { name: /^Record this/ });
  else await screen.findByText(/^(The pages Databricks reads|You approved this|Show it)/);
  expect(twice()).toEqual([]);
});

it("has a line of its own for each part when the package has no summary, as one from before it", async () => {
  const api = open("gapPackage", "validationWaits");
  const get = api.validations.getPackage;
  vi.spyOn(api.validations, "getPackage").mockImplementation(async (id) => ({ ...(await get.call(api.validations, id)), summary: null }));
  await act(async () => window.dispatchEvent(new Event("focus")));
  cleanup();
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  await screen.findByRole("button", { name: "Approve this package" });
  const lines = [...document.querySelectorAll(".fp-val-package > details")].map((d) => [d.querySelector("summary")!.textContent, d.hasAttribute("open")]);
  expect(lines).toEqual([
    ["What was not compared", true],
    ["What spoke against an item before1 item", false],
    ["What your demo shows4 points, 1 reworded, 1 left out", false],
    [expect.stringMatching(/^The checklist44 items, score \d+$/), false],
    ["Files you withdrew1 name", false],
    [expect.stringMatching(/^Your description, files and answers/), false],
  ]);
});

it.each([
  [0, 0, "technical details"],
  [0, 1, "1 item in your words, technical details"],
  [1, 0, "1 item by your word only, technical details"],
  [2, 3, "2 items by your word only, 3 more items in your words, technical details"],
])("counts what is in the partner's words: %i only that, %i more", async (only, more, said) => {
  const api = createFakeApi("validations");
  const { manifest, summary } = await api.validations.getPackage("review");
  const items = manifest.items.map((i, n) => ({ ...i, claim: n < only + more ? "We do." : null, status: n < only ? ("claimed" as const) : ("verified" as const) }));
  render(<PackageContents manifest={{ ...manifest, points: [], items }} facts={[]} summed={summary !== null} />);
  expect(document.querySelector(".fp-val-package > details > summary .fp-val-part-count")!.textContent).toBe(said);
});

it("says what a change of the description does, only where there is something to lose (#514)", async () => {
  open("review");
  await click(await screen.findByRole("button", { name: /^Describe/ }));
  const note = /^After a change you may be asked/;
  await click(await within(await screen.findByRole("region", { name: "What your product does" })).findByRole("button", { name: "Change something" }));
  expect(screen.getByText(note)).toBeTruthy();
  expect(screen.queryByText(/^Three or four sentences do/)).toBeNull(); // in its place
  cleanup();
  open("describe");
  expect(await screen.findByText(/^Three or four sentences do/)).toBeTruthy();
  expect(screen.queryByText(note)).toBeNull();
});

it("has the button first once it is approved, and the contents behind one line", async () => {
  open("approved");
  const hold = await screen.findByRole("button", { name: "Hold to send" });
  const line = screen.getByText("You approved this package. See what is in it");
  expect(hold.compareDocumentPosition(line)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(document.querySelector("iframe")).toBeNull();
  await click(line);
  expect(main()).toContain("What Databricks reads first");
  expect(document.querySelectorAll("iframe")).toHaveLength(1);
  await click(line);
  expect(document.querySelector("iframe")).toBeNull();
});

it("shows a copied question once, and what stays in a new check only where one starts", async () => {
  const api = open("sent");
  await screen.findByText("Show it");
  const stays = /so does what we already compared/g;
  expect(main()).not.toMatch(stays);
  await click(screen.getByRole("button", { name: "Check my latest code" }));
  expect(main().match(stays)).toHaveLength(1);
  await act(async () => void (await api.validations.addQuestions("sent", [{ words: "Which regions?", item_id: null }])));
  await act(async () => api.fake.advance(1000));
  await screen.findByRole("button", { name: "Approve this package" });
  await click(screen.getByRole("button", { name: "See the full checklist" }));
  expect(main().match(/Which regions\?/g)).toHaveLength(1);
});

it("says that a copied question has no answer in one place besides the step, in each state of a check after a send (#464)", async () => {
  const api = open("sent");
  await screen.findByText("Show it");
  await act(async () => void (await api.validations.addQuestions("sent", [{ words: "Which regions?", item_id: null }, { words: "Who runs it?", item_id: null }])));
  const [first] = (await api.validations.get("sent")).questions!;
  await act(async () => void (await api.validations.answerQuestion("sent", first.question_id, "All of them.")));
  // The fact, in any of the words the page has for it
  const said = () => main().split("\n").filter((line) => /\b(?:no answer|not answered|without an answer|did not answer)\b/i.test(line));
  // While the app works, only the panel says it
  await screen.findByRole("heading", { level: 3, name: /^Your evidence is being compared/ });
  expect(said()).toEqual(["No answer yet."]);
  // At the review the step says it, and the line above Approve with its one button (#443)
  await act(async () => api.fake.advance(1000));
  await screen.findByRole("button", { name: "Approve this package" });
  expect(said()).toEqual(["Read exactly what will be sent, then approve it. A question you copied in from Databricks has no answer yet.", "1 copied question has no answer yet."]);
  expect(screen.queryAllByText(/^Answer them$/)).toEqual([]);
  // Approved, the line above Approve is gone, and the panel says it again
  await click(screen.getByRole("button", { name: "Approve this package" }));
  await screen.findByRole("button", { name: "Hold to send" });
  expect(said()).toEqual(["No answer yet."]);
});
