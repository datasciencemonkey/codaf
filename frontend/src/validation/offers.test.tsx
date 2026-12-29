import { cleanup, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { noEvidence, type FakeValidation } from "../api/fake/validations.fake";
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
  if (/check again under Prove/i.test(text)) fireEvent.click(screen.getByRole("button", { name: /^Prove/ }));
  if (/\bcheck again\b/i.test(text)) expect(pressable("Check again") || pressable("Check my logs"), text).toBe(true);
  if (/check your logs/i.test(text)) {
    const other = within(desk()).queryByRole("button", { name: "Use your logs" });
    if (other) fireEvent.click(other);
    expect(pressable("Check my logs"), text).toBe(true);
  }
  if (/check your latest code/i.test(text)) expect(pressable(/^(Check my latest code|Start a new check)$/), text).toBe(true);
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

const LOGS = { work_id: "w1", kind: "log_check" as const, file_id: null, updated_at: "2026-12-29T10:00:00Z", needs: null };

it("offers no download in the next check, before it has a package of its own", async () => {
  await open("validations", "sent");
  offered();
  fireEvent.click(screen.getByRole("button", { name: "Check my latest code" }));
  fireEvent.click(screen.getByRole("button", { name: "Start a new check" }));
  await waitFor(() => expect(words()).not.toMatch(/outbox/));
  offered();
});

it("lets the logs be searched again when they speak against an item, also while they wait for others", async () => {
  await open("validationWaits", "fixLogs", (v) => {
    v.work = [{ ...LOGS, state: "waiting", waiting_for: "time", error_code: null, failed_items: null, tries_again_at: "2099-01-01T00:00:00Z" }];
  });
  expect(words()).toContain("then check your logs");
  offered();
  // Something from it was found, so nothing says that there is nothing
  expect(desk().textContent).not.toContain("There is nothing from it in the logs yet");
});

it("has the button under Prove that the step for the package names, when only items could not be searched", async () => {
  await open("validationWaits", "gapPackage", (v) => {
    const item = "connected.uc.managed_tables";
    v.facts.writes_data = { value: true, reason: null, at: "2026-12-29T10:00:00Z" };
    v.evidence[item] = [noEvidence({ answer: "not_found", file_id: "demo1" })];
    v.notCompared = [{ source: "log", file_id: null, why: "No SQL warehouse was running.", item_ids: [item] }];
    v.work = [{ ...LOGS, state: "failed", waiting_for: null, error_code: "warehouse_not_running", failed_items: [{ item_id: item, error_code: "warehouse_not_running" }], tries_again_at: null }];
    v.code = "review_package";
    v.says = ["you", "Read exactly what will be sent, then approve it. Your logs were not searched, because no SQL warehouse is running. If you can start one, check again under Prove first. Or go on: the package says that they were not searched."];
  });
  offered();
});
