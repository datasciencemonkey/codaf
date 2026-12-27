import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";

// The chat's card for the open validation (#379).

const open = (api: FakeApi, path: string) => {
  window.history.replaceState(null, "", `#validations${path}`);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
};
const card = () => screen.queryByRole("region", { name: /^Where .* stands$/ });
const go = (hash: string) =>
  act(async () => {
    window.history.pushState(null, "", hash);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

it("says the open validation's product, stage and next step, and goes there without a second main button", async () => {
  const api = createFakeApi("validations");
  open(api, "/prove");
  await waitFor(() => expect(card()).not.toBeNull());
  expect(card()!.textContent).toBe("Acme PipelineProveShow more for this item: SQL connections carry your User-Agent.Go to this step");
  expect(within(card()!).queryAllByRole("button")).toEqual([]);
  expect(document.querySelectorAll(".fp-next-action, .fp-val-lava").length).toBe(1);
  expect(card()!.querySelector("[data-testid=a2ui-blocked]")).toBeNull();
  expect(card()!.closest("aside")!.getAttribute("aria-label")).toBe("Agent");
  // From the page's own read: nothing more is asked for it
  expect(api.fake.requests.filter((r) => r === "STREAM /api/validations/prove/stream").length).toBe(1);

  fireEvent.click(within(card()!).getByRole("link", { name: "Go to this step" }));
  await waitFor(() => expect(document.activeElement?.id).toBe("val-next"));
  expect(window.location.hash).toBe("#validations/prove");
});

it("follows the step, and is there only while a validation is open in this view", async () => {
  const api = createFakeApi("validations");
  api.fake.world.me.developer_mode = true;
  open(api, "/upload");
  await waitFor(() => expect(card()!.textContent).toContain("Upload a recording"));
  const v = api.fake.world.validations.list.find((x) => x.id === "upload")!;
  v.expectations = null;
  await act(async () => void window.dispatchEvent(new Event("focus")));
  await waitFor(() => expect(card()!.textContent).toMatch(/^Acme LoaderDescribeSay in your own words/));
  await go("#validations");
  await screen.findByRole("heading", { name: "Your validations" });
  expect(card()).toBeNull();
  await go("#validations/sent");
  await waitFor(() => expect(card()!.textContent).toContain("SentReady for Databricks to review."));
  fireEvent.click(screen.getByRole("button", { name: "Developer" }));
  await waitFor(() => expect(window.location.hash).toBe("#home"));
  expect(card()).toBeNull();
});

it("shows a product's name as text, whatever it is", async () => {
  const api = createFakeApi("validations");
  api.fake.world.validations.list.find((x) => x.id === "prove")!.product = "<img src=x> [a](https://evil.example)";
  open(api, "/prove");
  await waitFor(() => expect(card()!.textContent).toContain("<img src=x> [a](https://evil.example)"));
  expect(card()!.querySelectorAll("img").length).toBe(0);
  expect(card()!.querySelectorAll("a").length).toBe(1);
});
