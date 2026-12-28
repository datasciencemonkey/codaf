import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import type { ItemStatus, Manifest } from "../api/validations";
import { noEvidence } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";
import { missingProof } from "./MissingProof";

// Must-haves that nothing shows, named right above Approve (#443).

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

const NAME = "Must-haves without evidence";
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

it("names two unproven must-haves right above Approve, which stays available, and opens the checklist", async () => {
  const { approve, titles } = await review(2);
  expect(notice().textContent).toContain("2 must-haves have no evidence.");
  expect([...notice().querySelectorAll("li")].map((li) => li.textContent)).toEqual(titles);
  expect(notice().textContent).not.toContain("only your word");
  expect(notice().nextElementSibling!.contains(approve)).toBe(true);
  expect(approve.disabled).toBe(false);
  fireEvent.click(within(notice()).getByRole("button", { name: "Show more first" }));
  const checklist = await screen.findByRole("region", { name: "Your checklist" });
  expect(document.activeElement).toBe(checklist);
  expect(screen.getByRole("button", { name: /^Prove/ }).getAttribute("aria-pressed")).toBe("true");
  await act(async () => fireEvent.click(approve));
  await screen.findByRole("button", { name: "Hold to send" });
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
});

it("counts the only claimed ones apart", async () => {
  const { titles } = await review(1, 1);
  const [none, claimed] = [...notice().querySelectorAll("ul")].map((ul) => ul.parentElement!.textContent);
  expect(none).toBe(`1 must-have has no evidence.${titles[0]}`);
  expect(claimed).toBe(`1 must-have has only your word. Databricks will check it.${titles[1]}`);
});

it("shows nothing when none is missing", async () => {
  await review(0);
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
});

it("takes only must-haves, and none that has some evidence, does not apply, or is for Databricks", () => {
  const statuses: ItemStatus[] = ["open", "unclear", "claimed", "partly", "shown", "verified", "failed", "conflict", "not_applicable", "databricks"];
  const items = statuses.flatMap((status) => [true, false, null].map((must_pass) => ({ item_id: `${status}${must_pass}`, title: `${status} ${must_pass}`, must_pass, status, claim: null, evidence: [], unanswered: [] })));
  expect(missingProof(items as Manifest["items"])).toEqual({ none: ["open true", "unclear true"], claimed: ["claimed true"] });
});
