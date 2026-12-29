import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import type { ItemStatus, Manifest } from "../api/validations";
import { noEvidence } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";
import { missingProof } from "./MissingProof";

// What would help most, said right above Approve and holding nothing (#443, #567).

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

const NAME = "What would help most";
const notice = () => screen.getByRole("region", { name: NAME });

/** The package page, with these must-haves shown by nothing and those only claimed. */
async function review(open: number, claimed = 0) {
  const api = createFakeApi("validations");
  const v = api.fake.world.validations.list.find((x) => x.id === "review")!;
  const { manifest } = await api.validations.getPackage("review");
  const must = manifest.items.filter((i) => i.must_pass && i.status === "verified").slice(0, open + claimed);
  must.forEach((i, n) => (v.evidence[i.item_id] = n < open ? [] : [noEvidence({ source: "partner", words: "We do." })]));
  window.history.replaceState(null, "", "#validations/review");
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  const approve = (await screen.findByRole("button", { name: "Approve this package" })) as HTMLButtonElement;
  return { approve, titles: must.map((i) => i.title) };
}

it("says once what would help most, folded, right above Approve, which stays available, and opens the checklist", async () => {
  const { approve, titles } = await review(2);
  const fold = notice().querySelector("details")!;
  expect(fold.open).toBe(false);
  expect(fold.querySelector("summary")!.textContent).toBe("Showing 2 more must-haves would help most. This stops nothing.");
  expect([...notice().querySelectorAll("li")].map((li) => li.textContent)).toEqual(titles);
  expect(notice().textContent).not.toContain("your word");
  expect(notice().nextElementSibling!.contains(approve)).toBe(true);
  expect(approve.disabled).toBe(false);
  expect(screen.queryByRole("region", { name: "Your checklist" })).toBeNull();
  fireEvent.click(within(notice()).getByRole("button", { name: "Show more first", hidden: true }));
  const checklist = await screen.findByRole("region", { name: "Your checklist" });
  expect(document.activeElement).toBe(checklist);
  await act(async () => fireEvent.click(approve));
  await screen.findByRole("button", { name: "Hold to send" });
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
});

it("counts the only claimed ones with them, and names them apart", async () => {
  const { titles } = await review(1, 1);
  expect(notice().querySelector("summary")!.textContent).toBe("Showing 2 more must-haves would help most. This stops nothing.");
  expect([...notice().querySelectorAll("ul")].map((ul) => ul.textContent)).toEqual(titles);
  expect(notice().querySelectorAll("ul")[1].previousElementSibling!.textContent).toBe("Only your word so far:");
});

it("shows nothing when none is missing", async () => {
  await review(0);
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
});

it("names the copied questions that have no answer yet, also when nothing else is missing (#451)", async () => {
  const api = createFakeApi("validations");
  const v = api.fake.world.validations.list.find((x) => x.id === "review")!;
  const { get, getPackage } = api.validations;
  const question = { question_id: "q1", item_id: null, title: null, words: "Which\u202e regions?", answer: null, after_check: 1 };
  await get("review");
  // Added by another tab, so this page still has the package in the step
  vi.spyOn(api.validations, "getPackage").mockImplementation(async (id) => {
    v.questions = [question];
    return getPackage(id).finally(() => (v.questions = []));
  });
  window.history.replaceState(null, "", "#validations/review");
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  const box = await screen.findByRole("region", { name: NAME });
  expect(box.textContent).toMatch(/^1 copied question has no answer yet\.Not about one item: WhichU\+202E regions\?Answer it$/);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Approve this package" }).disabled).toBe(false);
});

it("takes only must-haves, and none that has some evidence, does not apply, or is for Databricks", () => {
  const statuses: ItemStatus[] = ["open", "unclear", "claimed", "partly", "shown", "verified", "failed", "conflict", "not_applicable", "databricks"];
  const items = statuses.flatMap((status) => [true, false, null].map((must_pass) => ({ item_id: `${status}${must_pass}`, title: `${status} ${must_pass}`, must_pass, status, claim: null, claim_from_check: null, evidence: [], unanswered: [] })));
  expect(missingProof(items as Manifest["items"])).toEqual({ none: ["open true", "unclear true"], claimed: ["claimed true"] });
});
