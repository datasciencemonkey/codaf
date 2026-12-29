import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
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
afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

it("says the open validation's product, stage and next step, and goes there without a second main button", async () => {
  const api = createFakeApi("validations");
  open(api, "/prove");
  await waitFor(() => expect(card()).not.toBeNull());
  expect(card()!.textContent).toBe("Acme PipelineReviewRead exactly what will be sent, then approve it.Go to this step");
  expect(within(card()!).queryAllByRole("button")).toEqual([]);
  await waitFor(() => expect(document.querySelectorAll(".fp-next-action, .fp-val-lava").length).toBe(1)); // the package is read after the step
  expect(card()!.querySelector("[data-testid=a2ui-blocked]")).toBeNull();
  expect(card()!.closest("aside")!.getAttribute("aria-label")).toBe("Agent");

  fireEvent.click(within(card()!).getByRole("link", { name: "Go to this step" }));
  await waitFor(() => expect(document.activeElement?.id).toBe("val-next"));
  expect(window.location.hash).toBe("#validations/prove");
});

it("asks for nothing more than the page does, however long it stays open", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const api = createFakeApi("validations");
  open(api, "/prove");
  await waitFor(() => expect(card()).not.toBeNull());
  await act(async () => void (await vi.advanceTimersByTimeAsync(1000)));
  const asked = () => api.fake.requests.filter((r) => r.includes("/api/validations"));
  const before = asked();
  expect(before.filter((r) => r === "GET /api/validations/prove").length).toBeGreaterThan(0);
  expect(before.filter((r) => r.startsWith("STREAM")).length).toBe(1);
  await act(async () => void (await vi.advanceTimersByTimeAsync(10 * 60_000)));
  expect(asked()).toEqual(before);
});

it("goes to the page itself, also when the agent's settings were open as the card was made", async () => {
  open(createFakeApi("validations"), "/prove/agent");
  await waitFor(() => expect(card()).not.toBeNull());
  const link = () => within(card()!).getByRole("link", { name: "Go to this step" });
  // An address of its own, so it also opens in a new tab
  expect(link().getAttribute("href")).toBe("#validations/prove");
  await go("#validations/prove");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(link().getAttribute("href")).toBe("#validations/prove");
});

it("uncovers the page when its link is followed, and is not there while the panel rests", async () => {
  open(createFakeApi("validations"), "/prove");
  await waitFor(() => expect(card()).not.toBeNull());
  const sizes = () => screen.getByRole("group", { name: "Panel size" });
  fireEvent.click(within(sizes()).getByRole("button", { name: /^Full/ }));
  const pressed = () => sizes().querySelector('[aria-pressed="true"]')!.textContent;
  expect(pressed()).toBe("Full");
  fireEvent.click(within(card()!).getByRole("link", { name: "Go to this step" }));
  expect(pressed()).toBe("Dock");
  await waitFor(() => expect(document.activeElement?.id).toBe("val-next")); // the link has arrived
  fireEvent.click(screen.getByRole("button", { name: "Collapse to the composer" }));
  expect(screen.getByRole("textbox", { name: "Message to the agent" })).toBeTruthy();
  expect(card()).toBeNull();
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
  await waitFor(() => expect(card()!.textContent).toContain("In your outboxYour package was put in your outbox."));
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
