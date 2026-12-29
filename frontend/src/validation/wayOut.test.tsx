import { act, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { everyWait, noEvidence, validationView, type FakeValidation } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";
import { waysToShow } from "./checklistModel";
import { againstOf } from "./WayOut";

// How a partner clears what speaks against a must-have, from inside the step (#439)
configure({ asyncUtilTimeout: 3000 });

const TABLES = "connected.uc.managed_tables";
const open = (id: string, change: (v: FakeValidation) => void = () => {}) => {
  const api = createFakeApi(id === "fix" || id === "review" ? "validations" : "validationWaits");
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  change(v);
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  return { api, v };
};
const desk = () => within(document.querySelector<HTMLElement>(".fp-val-desk")!);
const press = async (name: string | RegExp) => act(async () => fireEvent.click(await desk().findByRole("button", { name })));
const heading = (name: RegExp) => screen.findByRole("heading", { level: 3, name });
/** What is Lava now: the page's one main action. */
const main = () => [...document.querySelectorAll(".fp-next-action, [data-main] .fp-confirm-btn")].map((b) => b.getAttribute("aria-label") ?? b.textContent);
const contradictions = async (api: FakeApi, id: string) => (await api.validations.getPackage(id)).manifest.earlier_contradictions;

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

it("clears a contradicting clip: names it, says what goes with it, and Remove is in the step", async () => {
  // It says nothing about this item, so nothing goes with it there
  const { api, v } = open("fix", (v) => (v.evidence["connected.guided_setup"] = [noEvidence({ answer: "not_found", file_id: "demo1" })]));
  await heading(/^A file you uploaded speaks against this item: .* It counts until you remove it\.$/);
  expect(desk().getByText("Your demo speaks against this (acme-sync-demo.mp4).")).toBeTruthy();
  const row = within(desk().getByRole("list", { name: "Files that speak against it" })).getByRole("listitem");
  expect(row.textContent).toContain("This demo speaks against the item, and counts until you remove it.");
  expect(row.textContent).toMatch(/Removing it also takes away what it shows for 3 other items: \S.*, .*, .*\./);
  expect(row.textContent).toContain("It is your only demo, so you will be asked for a new one.");
  expect(desk().getByText(/^Your package will still say what spoke against this item/)).toBeTruthy();
  // Nothing else shows it yet, so a new recording comes first
  expect(main()).toEqual(["Choose a recording"]);
  await press("Remove acme-sync-demo.mp4");
  expect(v.files[0].state).toBe("checked"); // asked once
  await press("Confirm remove");
  await heading(/^Upload a recording/);
  expect(await contradictions(api, "fix")).toMatchObject([{ source: "demo", name: "acme-sync-demo.mp4", why: "The file was removed.", items: [{ item_id: TABLES }] }]);
});

it("names both diagrams after a conflict, and removing the old one is the main action", async () => {
  open("fixDiagram");
  await heading(/^A file you uploaded speaks against this item: /);
  expect(desk().getByText("Your diagram speaks against this (old-plan.png).")).toBeTruthy();
  expect(desk().getByText("Your diagram shows this (new-plan.png, page 2).")).toBeTruthy();
  expect(main()).toEqual(["Remove old-plan.png"]);
  expect(desk().queryByText(/^Upload a diagram of/)).toBeNull(); // that is done, and clears nothing
  expect(desk().queryByText(/It is your only/)).toBeNull();
  expect(desk().queryByRole("button", { name: "Choose a recording" })).toBeNull();
  // Another version of what disagrees, not a recording
  await press("Upload a diagram");
  expect(desk().getByRole("button", { name: "Choose a diagram" })).toBeTruthy();
  await press("Remove old-plan.png");
  await press("Confirm remove");
  await heading(/^Show more for this item/);
});

it("goes on to the next file that speaks against it, with the keyboard", async () => {
  open("fixDiagram", (v) => {
    v.evidence["connected.diagram"].push(noEvidence({ source: "document", answer: "contradicts", file_id: "guide" }));
    v.files.push({ ...v.files[1], file_id: "guide", kind: "other", name: "guide.pdf" });
  });
  await heading(/^Files you uploaded speak against this item: .* They count until you remove them\.$/);
  expect(main()).toEqual(["Remove old-plan.png"]); // one main action, however many files
  expect(desk().queryByText(/It is your only/)).toBeNull(); // no document has to be there
  desk().getByRole("button", { name: "Remove old-plan.png" }).focus();
  await press("Remove old-plan.png");
  await press("Confirm remove");
  await waitFor(() => expect(document.activeElement?.getAttribute("aria-label")).toBe("Remove guide.pdf"));
});

it("clears a contradicting commit with Check my latest code, the main action", async () => {
  const { api, v } = open("fixCode");
  await heading(/^Your code speaks against this item: .* then check your latest code\.$/);
  expect(main()).toEqual(["Check my latest code"]);
  expect(desk().getByText(/^Your code was read at commit/).textContent).toContain("4f1c2a90b7de");
  await press("Check my latest code");
  expect(desk().getByText("Start a new check of the newest commit in acme/vault?")).toBeTruthy();
  expect(main()).toEqual(["Start a new check"]);
  await press("Start a new check");
  // It stands until the newest commit was read, and nobody is asked to fix it again meanwhile
  await heading(/^Your evidence is being compared with the checklist\.$/);
  expect(await contradictions(api, "fixCode")).toEqual([]);
  await act(async () => api.fake.advance(1000));
  await heading(/^Show more for this item/);
  expect(v.cycle).toBe(2);
  expect(await contradictions(api, "fixCode")).toMatchObject([{ check_number: 1, source: "repo", commit_sha: "4f1c2a90b7de3318c05a6f2e9d714b8860aa3c55", why: "That code is no longer the code under review." }]);
});

it("says that the same repository is saved already, and offers the new check there", async () => {
  const { v } = open("fixCode");
  await heading(/^Your code speaks/);
  await press("Point to your code");
  await press("Save the repository");
  const said = await desk().findByRole("alert");
  expect(said.textContent).toContain("This code is saved already, so nothing changed");
  expect(within(said.parentElement!).getByRole("button", { name: "Check my latest code" })).toBeTruthy();
  expect(v.cycle).toBe(1);
});

it("lets the logs be searched again, also when no User-Agent was needed for it", async () => {
  const { api } = open("fixLogs", (v) => (v.userAgent = null));
  await heading(/^Your logs speak against this item/);
  expect(main()).toEqual(["Check my logs"]);
  await press("Check my logs");
  expect(api.fake.requests).toContain("POST /api/validations/fixLogs/check");
});

it("shows before the approval what spoke against an item, by name, and it does not stop a send", async () => {
  open("review");
  await screen.findByRole("button", { name: "Approve this package" });
  const part = document.querySelector<HTMLDetailsElement>("[data-part=earlier]")!;
  expect(part.querySelector("summary")!.textContent).toBe("What spoke against an item before1 item");
  expect(part.textContent).toContain("first-try.mp4 (not in this package), in check 1. The file was removed.");
  expect(part.textContent).toContain("at 1:13 to 1:18");
  expect((screen.getByRole("button", { name: "Approve this package" }) as HTMLButtonElement).disabled).toBe(false);
});

it("treats an uploaded bundle as a file to remove, and offers what disagrees before what is missing", () => {
  const view = validationView(everyWait(0).find((x) => x.id === "fixCode")!);
  const item = view.items.find((i) => i.item_id === TABLES)!;
  expect(againstOf(view, item)).toMatchObject({ files: [], code: true, main: "code" });
  view.files = [...view.files, { ...view.files[0], file_id: "bundle", kind: "repo_bundle", name: "code.bundle" }];
  view.cycle.source_file_id = "bundle";
  expect(againstOf(view, item)).toMatchObject({ files: [{ name: "code.bundle" }], code: false });
  expect(waysToShow(item)[0]).toBe("repo");
  expect(waysToShow(item).filter((w) => w === "repo")).toHaveLength(1);
});
