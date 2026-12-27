import { act, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { atAbout, stepRetriesAt, waitsOf } from "./waits";
import { noEvidence, validationView } from "../api/fake/validations.fake";

// What the background work waits for (#379), on the fake backend's words for each wait.

configure({ asyncUtilTimeout: 3000 });

const open = async (id: string, change?: (v: ReturnType<typeof world>) => void) => {
  const api = createFakeApi("validationWaits");
  change?.(world(api, id));
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  await waitFor(() => expect(document.querySelector(".fp-val-desk")).toBeTruthy());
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

    world(api, "comparing").comparison = { items_compared: 4, items_to_compare: 8 };
    await act(async () => window.dispatchEvent(new Event("focus")));
    await screen.findByRole("heading", { level: 3, name: /4 of 8 items done/ });
    expect(bar.getAttribute("aria-valuenow")).toBe("4");
    // Not read out again at every item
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
    const api = await open("paused");
    const before = api.fake.requests.length;
    vi.useFakeTimers();
    await act(async () => void vi.advanceTimersByTime(30 * 60_000));
    vi.useRealTimers();
    expect(api.fake.requests.slice(before).filter((r) => r.includes("/validations/paused"))).toEqual([]);
  });

  it("is not promised while a check runs, or when the step asks to check again", () => {
    expect(stepRetriesAt(view("paused"))).not.toBeNull();
    const running = view("paused", (v) => v.work.push({ ...v.work[0], work_id: "w2", kind: "repo_review", file_id: null, state: "running", tries_again_at: null }));
    expect(stepRetriesAt(running)).toBeNull();
    const again = view("paused", (v) => Object.assign(v, { code: "check_again", says: ["you", "Start one, then check again."] }));
    expect(waitsOf(again, "prove").retries).toEqual([]);
  });

  it("names the day when it is not today", () => {
    const now = new Date(2026, 11, 27, 15, 0);
    expect(atAbout(new Date(2026, 11, 27, 15, 5).toISOString(), now)).toMatch(/^at about 0?3:05|^at about 15:05/);
    expect(atAbout(new Date(2026, 11, 28, 15, 0).toISOString(), now)).toMatch(/^on Monday at about/);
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
