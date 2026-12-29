import { act, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { noEvidence, type FakeValidation } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";

// An item that applies only because nobody answered its question (#455)
configure({ asyncUtilTimeout: 3000 });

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
const desk = () => within(document.querySelector<HTMLElement>(".fp-val-desk")!);
const press = async (name: string | RegExp) => act(async () => fireEvent.click(await desk().findByRole("button", { name })));
const heading = (name: RegExp) => screen.findByRole("heading", { level: 3, name });
const asked = () => heading(/^Answer this first: Does the product load data into Databricks\? This item depends on it: Writes to managed tables by default\.$/);

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

it("asks the question in the step, and a no with its reason takes the item away", async () => {
  const { api, v } = open();
  await asked();
  const answer = desk().getByRole("radiogroup", { name: QUESTION });
  // Nothing is chosen for them, and nothing on the page counts against them yet
  expect((within(answer).getAllByRole("radio") as HTMLInputElement[]).map((r) => r.checked)).toEqual([false, false]);
  expect(desk().getByText(/^“Writes the finished table back to Unity Catalog” is at 1:11 in your demo\. So the app took it as a yes\. You have not said so yourself\. .* counts only if you say yes\.$/)).toBeTruthy();
  expect(desk().getByText(/^Your demo speaks against this/)).toBeTruthy();
  expect(screen.getByRole("main").textContent).not.toMatch(/Evidence speaks against it|Fix first/);
  expect(desk().queryByRole("button", { name: /^(Remove|Choose)/ })).toBeNull();
  // Asked once on the page
  expect(screen.getAllByRole("radiogroup", { name: QUESTION, hidden: true })).toHaveLength(1);
  expect([...document.querySelectorAll(".fp-next-action")].map((b) => b.textContent)).toEqual(["Save my answer"]);

  fireEvent.click(within(answer).getByRole("radio", { name: "No" }));
  expect((desk().getByRole("button", { name: "Save my answer" }) as HTMLButtonElement).disabled).toBe(true);
  await press(/^Use “Our product/);
  await press("Save my answer");
  const title = await heading(/^Answer this first: (?!Does the product load)|^Show more for this item/);
  await waitFor(() => expect(document.activeElement).toBe(title));
  expect(v.facts.writes_data).toMatchObject({ value: false, reason: "Our product does not do this." });
  const { items } = (await api.validations.getPackage("question")).manifest;
  expect(items.find((i) => i.item_id === TABLES)).toMatchObject({ status: "not_applicable", evidence: [{ answer: "contradicts" }] });
});

it("goes on to what clears the item after a yes", async () => {
  open();
  await asked();
  fireEvent.click(desk().getByRole("radio", { name: "Yes" }));
  await press("Save my answer");
  await heading(/^A file you uploaded speaks against this item: Writes to managed tables/);
  expect(desk().getByRole("button", { name: "Remove acme-sync-demo.mp4" })).toBeTruthy();
});

it("takes the question out of a group being worked on, and keeps the other choices there", async () => {
  const { api, v } = open((v) => (v.evidence[TABLES] = []));
  await heading(/^Show more for this item/);
  const fold = screen.getByText(/taken as yes from what you showed us$/).closest("details")!;
  const pick = (group: HTMLElement) => fireEvent.keyDown(group.querySelector("input")!, { key: " " });
  const groups = () => within(fold).getAllByRole("radiogroup", { hidden: true });
  const others = groups().filter((g) => !g.textContent!.includes(QUESTION)).length;
  groups().forEach(pick);
  expect(others).toBeGreaterThan(0);
  v.evidence[TABLES] = [noEvidence({ answer: "contradicts", file_id: "demo1" })];
  await act(async () => void window.dispatchEvent(new Event("focus")));
  await asked();
  expect(screen.getAllByRole("radiogroup", { name: QUESTION, hidden: true })).toHaveLength(1);
  fireEvent.click(desk().getByRole("radio", { name: "No" }));
  await press(/^Use “Our product/);
  await press("Save my answer");
  await heading(/^Show more for this item/);
  expect(groups()).toHaveLength(others);
  expect(fold.querySelectorAll("[data-assumed]")).toHaveLength(0);
  await act(async () => void fireEvent.submit(fold.querySelector("form")!));
  await waitFor(async () => expect((await api.validations.get("question")).facts.filter((f) => f.value).length).toBe(1 + others));
  expect(v.facts.writes_data.value).toBe(false);
});

it("asks in the row of another such item too, before any way to clear it", async () => {
  open((v) => (v.evidence["connected.oauth.m2m"] = [noEvidence({ answer: "contradicts", file_id: "demo1" })]));
  await heading(/^Answer this first: Does the product connect to Databricks on its own/);
  const group = document.querySelector<HTMLElement>("[data-group=ask]")!;
  expect(document.querySelector("[data-group=fix]")).toBeNull();
  fireEvent.click(within(group).getByRole("button", { name: /^Writes to managed tables by default.*It may not apply/ }));
  expect(within(group).getByRole("radiogroup", { name: QUESTION })).toBeTruthy();
  expect(within(group).queryByRole("button", { name: /^(Remove|Upload|Tell us)/ })).toBeNull();
  fireEvent.click(within(group).getByRole("radio", { name: "No" }));
  fireEvent.change(within(group).getByLabelText(/^Why not/), { target: { value: "It only reads." } });
  await act(async () => fireEvent.click(within(group).getByRole("button", { name: "Save my answer" })));
  await waitFor(() => expect(document.querySelector("[data-group=ask]")).toBeNull());
});

it("shows one unsaved choice wherever its question is, and saves the reason given with it", async () => {
  const m2m = "connected.oauth.m2m";
  const { v } = open((v) => {
    v.evidence[m2m] = [noEvidence({ answer: "contradicts", file_id: "demo1" })];
    delete v.facts.uses_jdbc;
  });
  await heading(/^Answer this first: Does the product connect to Databricks on its own/);
  const row = document.querySelector<HTMLElement>("[data-group=ask]")!;
  const head = within(row).getByRole("button", { name: /^Writes to managed tables by default/ });
  fireEvent.click(head);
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
  await asked();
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

it("forgets an unsaved choice once no form shows its question", async () => {
  open((v) => (v.evidence["connected.oauth.m2m"] = [noEvidence({ answer: "contradicts", file_id: "demo1" })]));
  await heading(/^Answer this first: Does the product connect to Databricks on its own/);
  const answer = () => desk().getAllByRole("radio") as HTMLInputElement[];
  fireEvent.click(answer()[0]);
  expect(answer().map((r) => r.checked)).toEqual([true, false]);
  const go = (hash: string) => act(async () => {
    window.history.replaceState(null, "", hash);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  await go("#validations");
  await waitFor(() => expect(screen.queryByRole("heading", { level: 3, name: /^Answer this first/ })).toBeNull());
  await go("#validations/question");
  await heading(/^Answer this first: Does the product connect to Databricks on its own/);
  expect(answer().map((r) => r.checked)).toEqual([false, false]);
});

it("says before the approval which answers were only assumed", async () => {
  open((v) => {
    delete v.facts.uses_jdbc;
    v.evidence["connected.jdbc.driver"] = [];
  }, "review", "validations");
  await screen.findByRole("button", { name: "Approve this package" });
  expect(screen.getByText(/^One question has no answer and counts as a yes\. Answer no under Prove/)).toBeTruthy();
});
