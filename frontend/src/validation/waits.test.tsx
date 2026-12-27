import { act, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { atAbout, stepRetriesAt, waitsOf } from "./waits";
import { noEvidence, validationView } from "../api/fake/validations.fake";

// What the background work waits for (#379), on the fake backend's words for each wait.

configure({ asyncUtilTimeout: 3000 });

const open = async (id: string, change?: (v: ReturnType<typeof world>) => void, arrive?: () => Promise<unknown>) => {
  const api = createFakeApi("validationWaits");
  change?.(world(api, id));
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  await (arrive?.() ?? waitFor(() => expect(desk()).toBeTruthy()));
  expect(desk()).toBeTruthy();
  return api;
};
const world = (api: FakeApi, id: string) => api.fake.world.validations.list.find((v) => v.id === id)!;
const view = (id: string, change?: (v: ReturnType<typeof world>) => void) => {
  const v = world(createFakeApi("validationWaits"), id);
  change?.(v);
  return validationView(v);
};
const desk = () => document.querySelector<HTMLElement>(".fp-val-desk")!;
const panel = () => screen.queryByRole("region", { name: "Your checks" });
const times = (words: RegExp) => (document.querySelector(".fp-val-page")!.textContent!.match(words) ?? []).length;

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

describe("the comparison", () => {
  it("is a named bar with a value in the step, and moves with the page's own updates", async () => {
    const api = await open("comparing");
    const bar = within(desk()).getByRole("progressbar", { name: "Comparing your evidence" });
    expect([bar.getAttribute("aria-valuemin"), bar.getAttribute("aria-valuenow"), bar.getAttribute("aria-valuemax"), bar.getAttribute("aria-valuetext")]).toEqual(["0", "3", "8", "3 of 8 items done"]);
    expect(panel()).toBeNull();
    const said = desk().querySelector('[role="status"]')!.textContent;
    expect(said).toBe("Your evidence is being compared with the checklist.");

    world(api, "comparing").comparison = { items_compared: 4, items_to_compare: 8 };
    await act(async () => window.dispatchEvent(new Event("focus")));
    await screen.findByRole("heading", { level: 3, name: /4 of 8 items done/ });
    expect(bar.getAttribute("aria-valuenow")).toBe("4");
    // Not read out again at every item, and with no count that could disagree with the bar
    expect(desk().querySelector('[role="status"]')!.textContent).toBe(said);
  });

  it("is beside the checklist when the step is another one", async () => {
    await open("behind");
    expect(within(desk()).queryByRole("progressbar")).toBeNull();
    expect(within(panel()!).getByText(/12 of 40 items done/)).toBeTruthy();
    expect(within(panel()!).getByRole("progressbar", { name: "Comparing your evidence" }).getAttribute("aria-valuenow")).toBe("12");
  });

  it("shows no bar when nothing is compared", async () => {
    await open("comparing", (v) => (v.comparison = null));
    expect(within(desk()).getByText(/This page updates by itself/)).toBeTruthy();
    expect(screen.queryByRole("progressbar", { name: "Comparing your evidence" })).toBeNull();
  });
});

describe("a pause", () => {
  it("adds only the time to a step that says it is paused", async () => {
    await open("paused");
    expect(within(desk()).getByText(/^The next try is at about .+ 3 of 8 items are done\.$/)).toBeTruthy();
    expect(times(/temporary problem/g)).toBe(2); // the title, and the line that is read out
    expect(panel()).toBeNull();
  });

  it("is told beside the checklist when the step is another one", async () => {
    await open("pausedBehind");
    expect(within(panel()!).getByText(/^Reading your diagram hit a temporary problem\. You don't need to do anything\. The app tries again by itself at about/)).toBeTruthy();
    expect(within(panel()!).getByText(/^No SQL warehouse is running, so your logs were not searched\. Start one\. The app tries/)).toBeTruthy();
  });

  it("says that the logs have nothing yet, which is no problem", async () => {
    await open("noRows", (v) => (v.evidence["connected.uc.managed_tables"] = [noEvidence({ answer: "contradicts", file_id: "demo1" })]));
    expect(within(panel()!).getByText(/^There is nothing from your product in the logs yet\. The app looks again on \w+day at about/)).toBeTruthy();
    expect(times(/problem/g)).toBe(0);
  });

  it("says it in the step alone when the step is about the logs", async () => {
    await open("noRows");
    expect(desk().textContent).toMatch(/There is nothing from it in the logs yet\. The app looks again on \w+day/);
    expect(panel()).toBeNull();
  });

  it("reads the page again only when the server says so", async () => {
    vi.useFakeTimers();
    const api = await open("paused", undefined, () => act(async () => void (await vi.advanceTimersByTimeAsync(50))));
    const reads = () => api.fake.requests.filter((r) => r.includes("/validations/paused")).length;
    const before = reads();
    expect(before).toBeGreaterThan(0);
    await act(async () => void (await vi.advanceTimersByTimeAsync(30 * 60_000)));
    expect(reads()).toBe(before);
  });

  it("is not promised while a check runs, or when the step asks to check again", () => {
    expect(stepRetriesAt(view("paused"))).not.toBeNull();
    const running = view("paused", (v) => v.work.push({ ...v.work[0], work_id: "w2", kind: "repo_review", file_id: null, state: "running", tries_again_at: null }));
    expect(stepRetriesAt(running)).toBeNull();
    const again = view("paused", (v) => Object.assign(v, { code: "check_again", says: ["you", "Start one, then check again."] }));
    expect(waitsOf(again, "prove").retries).toEqual([]);
  });

  it("looks only at the step's own work while a file or the demo is waited for", async () => {
    const says = ["app", "Checking your file hit a temporary problem. The app tries it again by itself within 5 minutes. You don't need to do anything."] as ["app", string];
    const busy = (v: ReturnType<typeof world>) => {
      const [row] = v.work;
      v.work = [{ ...row, kind: "check_file", file_id: "diagram1" }, { ...row, kind: "read_demo", state: "running", error_code: null, tries_again_at: null, waiting_for: null }];
      Object.assign(v, { code: "wait_for_files", says, track: null, comparison: null });
    };
    await open("paused", busy);
    expect(within(desk()).getByText(/^The next try is at about/)).toBeTruthy();
    expect(panel()).toBeNull();
    // Its own demo is being read, so nothing is promised for that step
    expect(stepRetriesAt(view("paused", (v) => { busy(v); Object.assign(v, { code: "wait_for_demo", says: ["app", "Your demo is being read."] }); }))).toBeNull();
  });

  it("promises no time for the comparison while anything else runs", () => {
    const running = view("paused", (v) => {
      v.work.push({ ...v.work[0], work_id: "w2", kind: "check_file", file_id: "guide", state: "running", error_code: null, tries_again_at: null, waiting_for: null });
      v.says = ["app", "Your evidence is being compared with the checklist. 3 of 8 items done."];
    });
    expect(stepRetriesAt(running)).toBeNull();
  });

  it("counts only the newest row, and none that was cancelled", () => {
    const old = view("paused").work[0];
    const after = (over: object) => view("pausedBehind", (v) => (v.work = [{ ...old, kind: "log_check", file_id: null }, { ...old, kind: "log_check", file_id: null, tries_again_at: null, error_code: null, waiting_for: null, ...over }]));
    expect(waitsOf(after({ state: "done" }), "prove").retries).toEqual([]);
    expect(waitsOf(view("unchecked", (v) => (v.work[0].state = "cancelled")), "prove").unchecked).toEqual([]);
  });

  it("gives the earliest try of several", () => {
    const at = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();
    const two = (id: string) => view(id, (v) => {
      const row = { ...view("paused").work[0] };
      v.files = [...v.files, { ...v.files[0], file_id: "second" }];
      v.work = [{ ...row, tries_again_at: at(15) }, { ...row, file_id: "second", tries_again_at: at(1) }];
    });
    const first = two("pausedBehind");
    expect(waitsOf(first, "prove").retries.map((r) => r.at)).toEqual([first.work[1].tries_again_at]);
    const step = two("paused");
    expect(stepRetriesAt(step)).toBe(step.work[1].tries_again_at);
  });

  it("promises nothing when the step is the owner's", () => {
    expect(stepRetriesAt(view("paused", (v) => (v.says = ["you", "Your sign-in to Databricks has expired, so this is paused. Reload the page to go on."])))).toBeNull();
  });

  it("says that the comparison beside another step is paused", async () => {
    await open("behind", (v) => (v.work = [{ ...view("paused").work[0], kind: "log_check", file_id: null, error_code: "no_running_warehouse" }]));
    expect(within(panel()!).getByText(/^Comparing your evidence with the checklist is paused\. 12 of 40 items done\.$/)).toBeTruthy();
    expect(within(panel()!).getByRole("progressbar", { name: "Comparing your evidence, paused" })).toBeTruthy();
    expect(within(panel()!).queryByText(/being compared/)).toBeNull();
  });

  it("says nothing of a time that cannot be read", async () => {
    expect(stepRetriesAt(view("paused", (v) => (v.work[0].tries_again_at = "soon")))).toBeNull();
    await open("noRows", (v) => (v.work[0].tries_again_at = "soon"));
    expect(document.querySelector(".fp-val-page")!.textContent).not.toMatch(/Invalid|looks again/);
  });

  it("names the day when it is not today", () => {
    const now = new Date(2026, 11, 27, 15, 0);
    expect(atAbout(new Date(2026, 11, 27, 15, 5).toISOString(), now)).toMatch(/^at about 0?3:05|^at about 15:05/);
    expect(atAbout(new Date(2026, 11, 28, 15, 0).toISOString(), now)).toMatch(/^on Monday at about/);
    expect(atAbout(new Date(2027, 0, 2, 9, 0).toISOString(), now)).toMatch(/^on Saturday at about/);
    expect(atAbout(new Date(2027, 0, 3, 9, 0).toISOString(), now)).toMatch(/^on 3 January at about/);
    expect(atAbout(new Date(2026, 11, 27, 14, 59).toISOString(), now)).toBe("in a moment");
  });
});

describe("missing access", () => {
  it("gives the exact words to copy in the step, and one button to check again", async () => {
    const written = vi.fn((_: string) => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: written } });
    await open("grant");
    const ask = within(desk()).getByRole("group", { name: "What to ask an admin for" });
    expect(ask.textContent).toMatch(/^GRANT USE CATALOG[^\n]+;\nGRANT USE SCHEMA[^\n]+;\nGRANT SELECT/);
    await act(async () => void fireEvent.click(within(desk()).getByRole("button", { name: "Copy it" })));
    expect(written).toHaveBeenCalledWith(ask.textContent);
    expect(screen.getAllByRole("button", { name: "Check again" })).toHaveLength(1);
    expect(screen.getAllByRole("group", { name: "What to ask an admin for" })).toHaveLength(1);
  });

  it("stands beside the checklist when the step is another one", async () => {
    await open("grantBehind");
    expect(within(desk()).queryByRole("group", { name: "What to ask an admin for" })).toBeNull();
    expect(within(panel()!).getByRole("group", { name: "What to ask an admin for" }).textContent).toBe("Ask a workspace admin for access to the model acme-video-reader.");
    expect(within(panel()!).getByRole("button", { name: "Check again" })).toBeTruthy();
  });

  it("leaves the button to the step when that has the logs open", async () => {
    await open("noRows", (v) => (v.work = [{ ...view("grantBehind").work[0] }]));
    expect(within(desk()).getByRole("button", { name: "Check my logs" })).toBeTruthy();
    expect(within(panel()!).getByRole("group", { name: "What to ask an admin for" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Check again" })).toBeNull();
  });

  it("is not asked for while the row runs again", () => {
    expect(waitsOf(view("grantBehind", (v) => (v.work[0].state = "running")), "prove").needs).toEqual([]);
  });

  it("is not shown on a page that can only be read", async () => {
    await open("grantBehind", (v) => (v.sentAt = "2026-12-27T15:00:00Z"));
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: /^Prove/ })));
    expect(screen.getByRole("region", { name: "Your checklist" })).toBeTruthy();
    expect(panel()).toBeNull();
  });

  it("asks once for the same thing, and not for a file that was removed", () => {
    const twice = view("grantBehind", (v) => v.work.push({ ...v.work[0], work_id: "w2", kind: "log_check", file_id: null }));
    expect(waitsOf(twice, "prove").needs).toHaveLength(1);
    const gone = view("grantBehind", (v) => (v.files = v.files.map((f) => (f.file_id === "demo1" ? { ...f, state: "removed" } : f))));
    expect(waitsOf(gone, "prove").needs).toEqual([]);
  });
});

describe("items that could not be checked", () => {
  it("are listed by reason, folded, and never with a code", async () => {
    await open("unchecked");
    expect(within(panel()!).getByText(/^\d+ items could not be checked in your logs:$/)).toBeTruthy();
    const group = within(panel()!).getByText(/You do not have the access it needs\./).closest("li")!;
    expect(within(group).queryAllByRole("listitem")).toHaveLength(0);
    const all = within(group).getByRole("button", { name: /^Show \d+ items$/ });
    const count = Number(all.textContent!.match(/\d+/)![0]);
    expect(count).toBeGreaterThan(3);
    fireEvent.click(all);
    expect(within(group).getAllByRole("listitem")).toHaveLength(count);
    // The step's own item says it in the step, and only there
    expect(within(desk()).getByText(/^Not checked in your logs\. /)).toBeTruthy();
    expect(times(/permission_denied|statement_timeout|http_500/g)).toBe(0);
  });

  it("say so in the item, until something else settles it", () => {
    const before = waitsOf(view("unchecked"), "prove").unchecked.flatMap((u) => u.titles);
    const v = view("unchecked");
    const target = v.items.find((i) => i.title === before[0])!;
    target.status = "verified";
    expect(waitsOf(v, "prove").unchecked.flatMap((u) => u.titles)).not.toContain(before[0]);
    // The step's own item is not in the list
    expect(waitsOf({ ...view("unchecked"), next_step: { ...v.next_step, item_id: target.item_id } }, "prove").unchecked.flatMap((u) => u.titles)).not.toContain(before[0]);
  });

  it("are not repeated while they are tried again", () => {
    expect(waitsOf(view("unchecked", (v) => (v.work[0].state = "running")), "prove").unchecked).toEqual([]);
  });
});

it("offers to reload when the sign-in has expired, and says nothing about waiting", async () => {
  await open("signedOut");
  expect(within(desk()).getByRole("button", { name: "Reload the page" })).toBeTruthy();
  expect(within(desk()).queryByText(/updates by itself/)).toBeNull();
});
