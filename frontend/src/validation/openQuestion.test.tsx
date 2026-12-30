import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { noEvidence, type FakeValidation } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";

// An item that applies only because nobody answered its question (#455)

const TABLES = "connected.uc.managed_tables";
const QUESTION = "Does the product load data into Databricks?";
const open = (change: (v: FakeValidation) => void = () => {}, id = "question", world: "validationWaits" | "validations" = "validationWaits") => {
  const api = createFakeApi(world);
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  change(v);
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  return { api, v };
};
/** The full checklist, with the row of an item open. */
const ROW = "[data-group=ask]";
const row = () => within(document.querySelector<HTMLElement>(ROW)!);
async function openRow(title = /^Writes to managed tables by default.*It may not apply/) {
  const link = await screen.findByRole("button", { name: /^(See|Hide) the full checklist$/ });
  if (link.textContent!.startsWith("See")) await act(async () => fireEvent.click(link));
  fireEvent.click(row().getByRole("button", { name: title }));
}
const press = async (name: string | RegExp) => {
  const found = await row().findByRole("button", { name });
  await act(async () => fireEvent.click(found));
};

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

it("asks the question in the item's row, before any way to clear it, and a no with its reason takes the item away", async () => {
  const { api, v } = open();
  await openRow();
  expect(row().getByText("These may not apply")).toBeTruthy();
  expect(document.querySelector("[data-group=fix]")).toBeNull(); // nothing is held against it yet
  const answer = row().getByRole("radiogroup", { name: QUESTION });
  // Nothing is chosen for them
  expect((within(answer).getAllByRole("radio") as HTMLInputElement[]).map((r) => r.checked)).toEqual([false, false]);
  expect(row().getByText(/^“Writes the finished table back to Unity Catalog” is at 1:11 in your demo\. So the app took it as a yes\. You have not said so yourself\. .* counts only if you say yes\.$/)).toBeTruthy();
  expect(row().getByText(/^Your demo speaks against this/)).toBeTruthy();
  expect(row().queryByRole("button", { name: /^(Remove|Choose|Upload|Tell us)/ })).toBeNull();

  fireEvent.click(within(answer).getByRole("radio", { name: "No" }));
  expect((row().getByRole("button", { name: "Save my answer" }) as HTMLButtonElement).disabled).toBe(true);
  await press(/^Use “Our product/);
  await press("Save my answer");
  await waitFor(() => expect(document.querySelector(ROW)).toBeNull());
  expect(v.facts.writes_data).toMatchObject({ value: false, reason: "Our product does not do this." });
  const { items } = (await api.validations.getPackage("question")).manifest;
  expect(items.find((i) => i.item_id === TABLES)).toMatchObject({ status: "not_applicable", evidence: [{ answer: "contradicts" }] });
});

it("goes on to what clears the item after a yes", async () => {
  open();
  await openRow();
  fireEvent.click(row().getByRole("radio", { name: "Yes" }));
  await press("Save my answer");
  await waitFor(() => expect(document.querySelector("[data-group=fix]")).not.toBeNull());
  const fix = within(document.querySelector<HTMLElement>("[data-group=fix]")!);
  fireEvent.click(fix.getByRole("button", { name: /^Writes to managed tables/ }));
  expect(fix.getByRole("button", { name: "Remove acme-sync-demo.mp4" })).toBeTruthy();
});

it("shows one unsaved choice wherever its question is, and saves the reason given with it", async () => {
  const m2m = "connected.oauth.m2m";
  const { v } = open((v) => {
    v.evidence[m2m] = [noEvidence({ answer: "contradicts", file_id: "demo1" })];
    delete v.facts.uses_jdbc;
  });
  await openRow();
  const row = document.querySelector<HTMLElement>(ROW)!;
  const places = () => screen.getAllByRole("radiogroup", { name: QUESTION, hidden: true });
  const chosen = () => places().map((g) => (within(g).getAllByRole("radio", { hidden: true }) as HTMLInputElement[]).map((r) => r.checked));
  expect(places()).toHaveLength(2);
  const inRow = places().find((g) => row.contains(g))!;
  const inList = places().find((g) => !row.contains(g))!;
  const list = within(inList.closest("form")!);

  const other = list.getAllByRole("radiogroup", { hidden: true }).find((g) => g !== inList)!;
  const save = () => list.getByRole("button", { name: /^Save/, hidden: true }) as HTMLButtonElement;
  const no = (group: HTMLElement) => fireEvent.click(within(group).getByRole("radio", { name: "No", hidden: true }));

  no(inList);
  expect(chosen()).toEqual([[false, true], [false, true]]);
  fireEvent.change(list.getByLabelText(/^Why not/), { target: { value: "From the list." } });
  // Chosen again in the row, it is the row's: the list asks for no reason, and forgets the one it had
  no(inRow);
  expect(list.queryByLabelText(/^Why not/)).toBeNull();
  expect(within(inList).getByText(/^You chose this in another place on this page/)).toBeTruthy();
  fireEvent.click(within(other).getByRole("radio", { name: /^Yes/, hidden: true }));
  expect(save().disabled).toBe(false);
  no(other);
  expect((list.getByLabelText(/^Why not/) as HTMLInputElement).value).toBe("");

  // The button is off, and a screen reader hears why
  const why = within(row).getAllByRole("status").find((s) => s.textContent === "Say why not first.")!;
  expect(why).toBeTruthy();
  fireEvent.change(within(row).getByLabelText(/^Why not/), { target: { value: "From the row." } });
  expect(why.isConnected && why.textContent).toBe("");

  // The list saves its own answer only
  fireEvent.change(list.getByLabelText(/^Why not/), { target: { value: "For the other one." } });
  const before = Object.keys(v.facts);
  await act(async () => fireEvent.click(save()));
  await waitFor(() => expect(Object.keys(v.facts).length).toBe(before.length + 1));
  expect(Object.entries(v.facts).filter(([id]) => !before.includes(id)).map(([, f]) => f.reason)).toEqual(["For the other one."]);
  expect(v.facts.writes_data).toBeUndefined();
  await act(async () => fireEvent.click(within(row).getByRole("button", { name: "Save my answer" })));
  await waitFor(() => expect(v.facts.writes_data).toMatchObject({ value: false, reason: "From the row." }));
});

it("never keeps a reason for a question it was not typed for", async () => {
  open((v) => delete v.facts.uses_jdbc);
  await openRow();
  const form = within(screen.getAllByRole("button", { name: "Save answers" })[0].closest("form")!);
  const [first, second] = form.getAllByRole("radiogroup");
  const pick = (group: HTMLElement, name: string) => fireEvent.click(within(group).getByRole("radio", { name }));
  const why = () => form.getByLabelText(/^Why not/) as HTMLInputElement;
  pick(first, "No");
  fireEvent.change(why(), { target: { value: "For the first." } });
  pick(second, "No");
  expect([why().value, form.getByText(/^Why not/).textContent]).toEqual(["For the first.", "Why not? One line for all 2 answers with no, for the partner engineer"]);
  pick(first, "Yes");
  expect(why().value).toBe("");
  expect((form.getByRole("button", { name: "Save answers" }) as HTMLButtonElement).disabled).toBe(true);
});

it("forgets an unsaved choice of another visit", async () => {
  open();
  await openRow();
  const answer = () => row().getAllByRole("radio") as HTMLInputElement[];
  fireEvent.click(answer()[0]);
  expect(answer().map((r) => r.checked)).toEqual([true, false]);
  const go = (hash: string) => act(async () => {
    window.history.replaceState(null, "", hash);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  await go("#validations");
  await screen.findByRole("list", { name: "Validations" });
  await go("#validations/question");
  await openRow();
  expect(answer().map((r) => r.checked)).toEqual([false, false]);
});

it("says before the approval which answers were only assumed, and leads to them", async () => {
  open((v) => {
    delete v.facts.uses_jdbc;
    v.evidence["connected.jdbc.driver"] = [];
  }, "review", "validations");
  await screen.findByRole("button", { name: "Approve this package" });
  const box = await screen.findByRole("region", { name: "Questions without an answer" });
  expect(box.textContent).toMatch(/1 unanswered question counts as a yes\.A no takes its items off your list\./);
  fireEvent.click(within(box).getByRole("button", { name: "Answer it", hidden: true }));
  // In the card, with its fields open: there it is one press more, and not a list to go through
  const card = await screen.findByRole("region", { name: "What your product does" });
  await waitFor(() => expect(document.activeElement).toBe(within(card).getByRole("heading", { level: 4, name: /, by / })));
  expect(within(card).getByRole<HTMLInputElement>("radio", { name: "Not sure", checked: true }).closest("[role=radiogroup]")!.textContent).toContain("Connect with JDBC");
});
