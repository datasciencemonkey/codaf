import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";

// The questions nobody answered, said right above Approve and holding nothing (#443, #567).

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

it("shows nothing when each question has an answer", async () => {
  window.history.replaceState(null, "", "#validations/review");
  render(<ApiProvider api={createFakeApi("validations")}><FloorShell /></ApiProvider>);
  await screen.findByRole("button", { name: "Approve this package" });
  expect(screen.queryByRole("region", { name: "Questions without an answer" })).toBeNull();
});

it("names the copied questions that have no answer yet (#451)", async () => {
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
  const box = await screen.findByRole("region", { name: "Questions without an answer" });
  expect(box.textContent).toMatch(/^1 copied question has no answer yet\.Not about one item: WhichU\+202E regions\?Answer it$/);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Approve this package" }).disabled).toBe(false);
});
