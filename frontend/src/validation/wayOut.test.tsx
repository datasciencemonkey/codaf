import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { everyWait, noEvidence, validationView, type FakeValidation } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";
import { waysToShow } from "./checklistModel";
import { againstOf } from "./WayOut";

// How a partner clears what speaks against a must-have, in its row of the full checklist (#439). Nothing asks for it: a send needs none of it (#567)

const TABLES = "connected.uc.managed_tables";
const open = (id: string, change: (v: FakeValidation) => void = () => {}) => {
  const api = createFakeApi(id === "fix" || id === "review" ? "validations" : "validationWaits");
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  change(v);
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  return { api, v };
};
const row = () => within(document.querySelector<HTMLElement>("[data-group=fix] .fp-val-check")!);
/** The full checklist, and the row that something speaks against in it. */
async function openRow() {
  fireEvent.click(await screen.findByRole("button", { name: "See the full checklist" }));
  fireEvent.click(row().getAllByRole("button")[0]);
  return row;
}
const press = async (name: string | RegExp) => {
  const found = await row().findByRole("button", { name });
  await act(async () => fireEvent.click(found));
};
const contradictions = async (api: FakeApi, id: string) => (await api.validations.getPackage(id)).manifest.earlier_contradictions;

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

it("clears a contradicting clip: names it, says what goes with it, and removes it", async () => {
  // It says nothing about this item, so nothing goes with it there
  const { api, v } = open("fix", (v) => (v.evidence["connected.guided_setup"] = [noEvidence({ answer: "not_found", file_id: "demo1" })]));
  const row = await openRow();
  expect(row().getByText("Your demo speaks against this (acme-sync-demo.mp4).")).toBeTruthy();
  const out = within(row().getByRole("list", { name: "Files that speak against it" })).getByRole("listitem");
  expect(out.textContent).toContain("This demo speaks against the item, and counts until you remove it.");
  expect(out.textContent).toMatch(/Removing it also takes away what it shows for 3 other items: \S.*, .*, .*\./);
  expect(out.textContent).toContain("It is your only demo, so you will be asked for a new one.");
  expect(row().getByText(/^Your package will still say what spoke against this item/)).toBeTruthy();
  await press("Remove acme-sync-demo.mp4");
  expect(v.files[0].state).toBe("checked"); // asked once
  await press("Confirm remove");
  await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ });
  expect(await contradictions(api, "fix")).toMatchObject([{ source: "demo", name: "acme-sync-demo.mp4", why: "The file was removed.", items: [{ item_id: TABLES }] }]);
});

it("stops nothing: the package can be approved, and the row says who goes through it with them", async () => {
  open("fix", (v) => v.evidence[TABLES].push(noEvidence({ source: "partner", words: "It writes managed tables." })));
  const approve = await screen.findByRole<HTMLButtonElement>("button", { name: "Approve this package" });
  await waitFor(() => expect(approve.disabled).toBe(false));
  const row = await openRow();
  expect(document.querySelector("[data-group=fix]")!.textContent).toContain("Something speaks against these 1Your partner engineer will ask about them. Nothing stops you from sending.");
  expect(row().getByText(/You say that it does this\. Your partner engineer will go through it with you\.$/)).toBeTruthy();
  expect([...document.querySelectorAll(".fp-next-action")]).toEqual([approve]); // none of the row's buttons
});

it("names both diagrams after a conflict, and removing the old one settles it", async () => {
  open("fixDiagram");
  const row = await openRow();
  expect(row().getByText("Your diagram speaks against this (old-plan.png).")).toBeTruthy();
  expect(row().getByText("Your diagram shows this (new-plan.png, page 2).")).toBeTruthy();
  expect(row().queryByText(/It is your only/)).toBeNull();
  // Another version of what disagrees, not a recording
  await press("Upload a diagram");
  expect(row().getByRole("button", { name: "Choose a diagram" })).toBeTruthy();
  await press("Remove old-plan.png");
  await press("Confirm remove");
  await waitFor(() => expect(document.querySelector("[data-group=fix]")).toBeNull());
});

it("goes on to the next file that speaks against it, with the keyboard", async () => {
  open("fixDiagram", (v) => {
    v.evidence["connected.diagram"].push(noEvidence({ source: "document", answer: "contradicts", file_id: "guide" }));
    v.files.push({ ...v.files[1], file_id: "guide", kind: "other", name: "guide.pdf" });
  });
  const row = await openRow();
  expect(row().queryByText(/It is your only/)).toBeNull(); // no document has to be there
  row().getByRole("button", { name: "Remove old-plan.png" }).focus();
  await press("Remove old-plan.png");
  await press("Confirm remove");
  await waitFor(() => expect(document.activeElement?.getAttribute("aria-label")).toBe("Remove guide.pdf"));
});

it("clears a contradicting commit with Check my latest code, and keeps the row open while the stage moves", async () => {
  const { api, v } = open("fixCode");
  const row = await openRow();
  expect(row().getByText(/^Your code was read at commit/).textContent).toContain("4f1c2a90b7de");
  await press("Check my latest code");
  expect(row().getByText("Start a new check of the newest commit in acme/vault?")).toBeTruthy();
  await press("Start a new check");
  // It stands until the newest commit was read, and that one is not known yet
  await screen.findByRole("heading", { level: 3, name: /^Your evidence is being compared with the checklist again before you can approve the package\.$/ });
  expect(row().getByText(/^This is about the last code that was read/).textContent).toContain("commit 4f1c2a90b7de.");
  expect(await contradictions(api, "fixCode")).toEqual([]);
  await act(async () => api.fake.advance(1000));
  await waitFor(() => expect(document.querySelector("[data-group=fix]")).toBeNull());
  expect(v.cycle).toBe(2);
  expect(await contradictions(api, "fixCode")).toMatchObject([{ check_number: 1, source: "repo", commit_sha: "4f1c2a90b7de3318c05a6f2e9d714b8860aa3c55", why: "That code is no longer the code under review." }]);
});

const POINT = "Point to the public repository that your code is in now.";
const COMES = "The code you point to now is not read yet. If it is fixed there, this clears by itself.";
const FAILED = "The code you point to now was not compared with this item.";
const REPO = { repo: "acme/other", source_file_id: null };
const BUNDLE = { repo: null, source_file_id: "good" };
it.each([
  ["a repository that is still to be read", { ...REPO, commit_sha: null }, { state: "ready" }, COMES],
  ["a repository whose look-up is tried again", { ...REPO, commit_sha: null }, { state: "waiting", waiting_for: "time", error_code: "timed_out" }, COMES],
  ["a repository that nobody can read", { ...REPO, commit_sha: null }, { state: "failed", error_code: "private_or_missing" }, `${FAILED} Make sure that the repository is public and its name is right, then check it again.`],
  ["a repository whose review failed", { ...REPO, commit_sha: "b".repeat(40) }, { state: "failed", error_code: "http_400" }, `${FAILED} Check it again.`],
  ["a bundle whose review failed", { ...BUNDLE, commit_sha: "b".repeat(40) }, { state: "failed", error_code: "http_400", file_id: "good" }, `${FAILED} Check it again.`],
  ["a bundle that could not be looked up", { ...BUNDLE, commit_sha: null }, { state: "failed", error_code: "no_head", file_id: "good" }, `${FAILED} Check it again.`],
  ["a bundle that is being read", { ...BUNDLE, commit_sha: null }, { state: "running", file_id: "good" }, COMES],
  ["a repository that no review was made for yet", { ...REPO, commit_sha: null }, null, `${FAILED} Check it again.`],
  ["no code", { repo: null, source_file_id: null, commit_sha: null }, { state: "failed", error_code: "private_or_missing" }, POINT],
] as const)("speaks of the code that a finding came from, and says what helps, with %s named now", async (_, cycle, review, advice) => {
  const old = { work_id: "r0", kind: "repo_review", file_id: null, updated_at: "2026-12-29T10:00:00Z", needs: null, state: "done", waiting_for: null, error_code: null, failed_items: null, tries_again_at: null } as const;
  const { api } = open("fixCode", (v) => {
    v.files = [...v.files, { ...v.files[0], file_id: "good", kind: "repo_bundle", name: "good.bundle" }];
    v.work = [old, ...(review ? [{ ...old, work_id: "r1", ...review }] : [])];
  });
  const get = api.validations.get;
  api.validations.get = async (id) => {
    const view = await get(id);
    return { ...view, cycle: { ...view.cycle, ...cycle } };
  };
  cleanup();
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  const row = await openRow();
  expect(row().getByText(/^This is about the last code that was read/).textContent).toBe(`This is about the last code that was read, commit 4f1c2a90b7de. ${advice}`);
  // The bundle that is here did not say it, or nobody can tell
  expect(row().queryByRole("list", { name: "Files that speak against it" })).toBeNull();
  expect(row().queryByText(/remov/i)).toBeNull();
  expect(row().queryByRole("button", { name: "Check my latest code" })).toBeNull();
  const again = row().queryByRole("button", { name: "Check my code again" });
  expect(again !== null).toBe(advice.startsWith(FAILED));
  if (!again) return;
  await act(async () => fireEvent.click(again));
  expect(api.fake.requests).toContain("POST /api/validations/fixCode/check");
});

it("says that the same repository is saved already, and offers the new check there", async () => {
  const { v } = open("fixCode");
  const row = await openRow();
  await press("Point to your code");
  await press("Save the repository");
  const said = await row().findByRole("alert");
  expect(said.textContent).toContain("This code is saved already, so nothing changed");
  expect(within(said.parentElement!).getByRole("button", { name: "Check my latest code" })).toBeTruthy();
  expect(v.cycle).toBe(1);
});

it("lets the logs be searched again, also when no User-Agent was needed for it, and while they wait for others", async () => {
  const waiting = { work_id: "w1", kind: "log_check", file_id: null, updated_at: "2026-12-29T10:00:00Z", needs: null, state: "waiting", waiting_for: "time", error_code: null, failed_items: null, tries_again_at: "2099-01-01T00:00:00Z" } as const;
  for (const change of [(v: FakeValidation) => void (v.userAgent = null), (v: FakeValidation) => void (v.work = [waiting])]) {
    const { api } = open("fixLogs", change);
    const row = await openRow();
    await press("Use your logs");
    // Something from it was found, so nothing says that there is nothing
    expect(row().queryByText(/There is nothing from it in the logs yet/)).toBeNull();
    await press("Check my logs");
    expect(api.fake.requests).toContain("POST /api/validations/fixLogs/check");
    cleanup();
  }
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
  expect(againstOf(view, item)).toMatchObject({ files: [], code: { older: false } });
  view.files = [...view.files, { ...view.files[0], file_id: "bundle", kind: "repo_bundle", name: "code.bundle" }];
  view.cycle.source_file_id = "bundle";
  expect(againstOf(view, item)).toMatchObject({ files: [{ name: "code.bundle" }], code: null });
  expect(waysToShow(item)[0]).toBe("repo");
  expect(waysToShow(item).filter((w) => w === "repo")).toHaveLength(1);
});
