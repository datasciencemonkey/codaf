import { cleanup, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { type FakeValidation } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";

// Whatever the step asks for, the page offers (#531). The server's half, that a note never takes the button's place and
// that the press does something, is `World.offered` in tests/test_validation_order_w9.py.

configure({ asyncUtilTimeout: 3000 });

const desk = () => document.querySelector<HTMLElement>(".fp-val-desk")!;
const words = () => desk().querySelector("h3")!.textContent!;
const world = (api: FakeApi, id: string) => api.fake.world.validations.list.find((v) => v.id === id)!;
const pressable = (name: string | RegExp) => screen.queryAllByRole("button", { name }).some((b) => !(b as HTMLButtonElement).disabled);

async function open(scenario: "validations" | "validationWaits", id: string, change?: (v: FakeValidation) => void) {
  const api = createFakeApi(scenario);
  change?.(world(api, id));
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  await waitFor(() => expect(desk()?.querySelector("h3")).toBeTruthy());
}

/** Fails with the step's words if one of the presses they name is not on the page. */
function offered() {
  const text = words();
  if (/\bcheck again\b/i.test(text)) expect(pressable("Check again"), text).toBe(true);
  // Only the package of the newest check can be downloaded (#515)
  expect(pressable("Download the package"), text).toBe(/^(Your package was put in your outbox|You said that you told Databricks)/.test(text));
  if (/^Your package was put in your outbox/.test(text)) expect(pressable("I told them"), text).toBe(true);
  if (/^Confirm what the demo shows/.test(text)) expect(pressable("Yes, that is right"), text).toBe(true);
  if (/Reload the page/.test(text)) expect(pressable("Reload the page"), text).toBe(true);
}

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

it("has the press for every step there is", async () => {
  let asks = 0;
  for (const scenario of ["validations", "validationWaits"] as const) {
    for (const { id } of createFakeApi(scenario).fake.world.validations.list) {
      await open(scenario, id);
      asks += Number(/check|reload/i.test(words()));
      offered();
      cleanup();
    }
  }
  expect(asks).toBeGreaterThan(8);
}, 30_000);

it("offers no download in the next check, before it has a package of its own", async () => {
  await open("validations", "sent");
  offered();
  fireEvent.click(screen.getByRole("button", { name: "Check my latest code" }));
  fireEvent.click(screen.getByRole("button", { name: "Start a new check" }));
  await waitFor(() => expect(words()).not.toMatch(/outbox/));
  offered();
});

it("has the reload that the review step names, when something waits for a new sign-in", async () => {
  await open("validationWaits", "gapPackage", (v) => {
    v.says = ["you", "Read exactly what will be sent, then approve it. Some of your evidence waits for a new sign-in. Reload the page, or go on."];
  });
  offered();
  expect(pressable("Check again")).toBe(true); // what was not compared can be, too
});
