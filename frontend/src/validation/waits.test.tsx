import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { waysFor } from "./Item";
import { atAbout, gapsOf, stepRetriesAt, waitsOf } from "./waits";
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

beforeEach(() => {
  window.localStorage.setItem("pf-view", "validation");
  // At noon: just before midnight, "in 5 minutes" is another day and the words name it
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 11, 27, 12, 0) });
});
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
    // The server keeps its time: a press now would search nothing
    expect(within(desk()).queryByRole("button", { name: "Check my logs" })).toBeNull();
    // With nothing to press there, the other ways are no "or"
    expect(within(desk()).getByRole("group", { name: "Other ways to show it" }).textContent).not.toMatch(/^Or/);
  });

  it("keeps the button for the logs when checking the rest again would bring nothing", async () => {
    await open("noRows", (v) => Object.assign(v, { work: [], checkNote: "Nothing else changed since the last check, so checking again only searches your logs again." }));
    expect(within(desk()).getByRole("button", { name: "Check my logs" })).toBeTruthy();
    expect(within(desk()).queryByText(/^Nothing else changed/)).toBeNull();
    expect(within(desk()).getByRole("group", { name: "Other ways to show it" }).textContent).toMatch(/^Or/);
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

  it("is told by the panel when the step does not say it, and not when the step asks to check again", () => {
    expect(stepRetriesAt(view("paused"))).not.toBeNull();
    // With something else running, the server's words are only about that
    const quiet = view("paused", (v) => (v.says = ["app", "Your evidence is being compared with the checklist. 3 of 8 items done."]));
    expect(stepRetriesAt(quiet)).toBeNull();
    expect(waitsOf(quiet, "prove").retries).toHaveLength(1);
    expect(waitsOf(view("paused"), "prove").retries).toEqual([]);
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

describe("evidence that was not compared", () => {
  it("is named under the step, with why and the items, and one button in the step", async () => {
    await open("gap");
    const list = within(panel()!);
    expect(list.getByText("acme-sync-demo.mp4.")).toBeTruthy();
    expect(list.getByText("Your code.")).toBeTruthy();
    expect(list.getByText(/The check did not finish because of an error\./)).toBeTruthy();
    fireEvent.click(list.getByRole("button", { name: "Show the items: Your code" }));
    expect(list.getAllByText(/User-Agent/).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "Check again" })).toHaveLength(1);
    // The step has said how many
    expect(panel()!.textContent).not.toMatch(/\d+ (checklist )?items/);
  });

  it("offers to check again beside the checklist, or says why that would bring nothing", async () => {
    await open("gapBehind");
    expect(within(panel()!).getByRole("button", { name: "Check again" })).toBeTruthy();
    cleanup();
    await open("gapVain");
    expect(within(panel()!).getByText(/^Nothing changed since the last check/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Check again" })).toBeNull();
  });

  it("shows the server's note in the step in place of the button", async () => {
    await open("grant", (v) => (v.checkNote = "Nothing changed since the last check, so checking again would give the same answers."));
    expect(within(desk()).getByText(/^Nothing changed since the last check/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Check again" })).toBeNull();
  });

  it("is no problem while something works on it, or waits to", async () => {
    await open("pending");
    expect(panel()).toBeNull();
    const code = (state: "running" | "waiting" | "failed") => view("gapBehind", (v) => {
      v.work = [{ ...view("paused").work[0], kind: "repo_review", file_id: "bundle", state }];
    });
    expect(gapsOf(code("running")).map((g) => g.what)).toEqual(["acme-sync-demo.mp4"]);
    expect(gapsOf(code("waiting"))).toHaveLength(1);
    expect(gapsOf(code("failed"))).toHaveLength(2);
  });

  it("is still one while another file is compared", () => {
    const other = view("gapBehind", (v) => {
      v.files = [...v.files, { ...v.files.find((f) => f.file_id === "demo1")!, file_id: "second" }];
      v.work = [{ ...view("comparing").work[0], file_id: "second" }];
    });
    expect(gapsOf(other).map((g) => g.what)).toEqual(["acme-sync-demo.mp4", "Your code"]);
  });

  it("has the only button while the step waits for the time of the logs", async () => {
    await open("noRows", (v) => (v.notCompared = world(createFakeApi("validationWaits"), "gapBehind").notCompared));
    expect(within(desk()).queryByRole("button", { name: /^Check/ })).toBeNull();
    expect(within(panel()!).getByRole("button", { name: "Check again" })).toBeTruthy();
  });

  it("is beside the checklist, and not beside the files", async () => {
    await open("gapBehind");
    expect(panel()).toBeTruthy();
    await act(async () => void fireEvent.click(within(screen.getByRole("navigation", { name: "Stages" })).getByRole("button", { name: /^Show/ })));
    expect(screen.getByRole("region", { name: "Your files" })).toBeTruthy();
    expect(panel()).toBeNull();
  });

  it("names no item by its id when the checklist has it no more, and does not leave it out", () => {
    const old = view("gapBehind", (v) => (v.notCompared = [{ source: "demo", file_id: "demo1", why: "It was not compared yet.", item_ids: ["old.id.1"] }]));
    expect(gapsOf(old).map((g) => g.titles)).toEqual([["an item that is no longer on the checklist"]]);
  });

  it("is not listed twice for logs that failed with their own reason", () => {
    const v = view("unchecked");
    const ids = v.work[0].failed_items!.map((f) => f.item_id);
    expect(gapsOf({ ...v, not_compared: [{ source: "log", file_id: null, why: "Nothing was found in the logs so far.", item_ids: ids }] }).flatMap((g) => g.titles)).toEqual(v.items.filter((i) => ids.includes(i.item_id) && i.status === "verified").map((i) => i.title));
  });

  it("is named above the package before it is approved, with its items in the fold", async () => {
    await open("gapPackage");
    await screen.findByRole("button", { name: "Approve this package" });
    const row = within(screen.getByRole("region", { name: "What Databricks reads first" })).getByText("Not compared by the app").closest("div")!;
    expect(row.querySelector("dd > p:not([hidden])")!.textContent).toMatch(/^The check did not finish.*acme-sync-demo\.mp4, with/);
    expect(document.querySelector("[data-part=uncompared]")!.textContent).toContain("acme-sync-demo.mp4. The check did not finish");
  });
});

describe("a check before the package", () => {
  const ORDER = /^Your package comes after this check, unless it finds something to fix\.$/;

  it.each(["gap", "changed"])("says that the package comes after it, and shows none yet (%s)", async (id) => {
    await open(id);
    expect(within(desk()).getByText(ORDER)).toBeTruthy();
    expect(within(desk()).getByRole("button", { name: "Check again" })).toBeTruthy();
    expect(document.querySelector(".fp-val-package")).toBeNull();
    expect(screen.queryByRole("button", { name: "Approve this package" })).toBeNull();
  });

  it("says nothing of a package while items are still to be shown", async () => {
    await open("changedBehind");
    expect(within(desk()).getByText(/^Your description or a moment you added changed/, { selector: "h3" })).toBeTruthy();
    expect(screen.queryByText(ORDER)).toBeNull();
  });

  it("promises no check that is not offered", async () => {
    await open("changed", (v) => (v.checkNote = "Nothing changed since the last check, so checking again would give the same answers."));
    expect(within(desk()).queryByRole("button", { name: "Check again" })).toBeNull();
    expect(screen.queryByText(ORDER)).toBeNull();
  });
});

it("shows a hidden character in the name of a file that was not compared as its code", async () => {
  const name = (v: ReturnType<typeof world>) => v.files.forEach((f) => (f.name = `demo${String.fromCodePoint(0x202e)}4pm.exe`));
  await open("gap", name);
  expect(within(panel()!).getByText("demoU+202E4pm.exe.")).toBeTruthy();
  cleanup();
  await open("gapPackage", name);
  await screen.findByRole("button", { name: "Approve this package" });
  expect(document.querySelector("[data-part=uncompared]")!.textContent).toContain("demoU+202E4pm.exe. The check did not finish");
});

it("tells a pause once when the server adds it to another wait", async () => {
  await open("alsoPaused");
  expect(panel()).toBeNull();
  expect(within(desk()).getByText(/^The next try is at about/)).toBeTruthy();
  // The title has the count, so the line below it has not
  expect(within(desk()).getByRole("progressbar").getAttribute("aria-valuetext")).toBe("3 of 8 items done");
  expect(desk().textContent!.match(/3 of 8/g)).toHaveLength(1);
});

it.each([["alsoGrant", 1], ["alsoWarehouse", 0]])("asks once, with the button, when the server adds what a person has to do to another wait (%s)", async (id, needs) => {
  await open(id);
  for (const stage of [null, /^Prove/]) {
    if (stage) await act(async () => void fireEvent.click(within(screen.getByRole("navigation", { name: "Stages" })).getByRole("button", { name: stage })));
    expect(screen.getAllByRole("button", { name: "Check again" })).toHaveLength(1);
    expect(within(desk()).getByRole("button", { name: "Check again" })).toBeTruthy();
    expect(screen.queryAllByRole("group", { name: "What to ask an admin for" })).toHaveLength(needs);
    expect(panel()).toBeNull();
  }
});

it("offers to search the logs at once when they failed for an item, and only then before their time", async () => {
  await open("logsPartly");
  expect(within(desk()).getByText(/There is nothing from it in the logs yet/)).toBeTruthy();
  expect(within(desk()).getByRole("button", { name: "Check my logs" })).toBeTruthy();
  expect(within(desk()).getByRole("group", { name: "Other ways to show it" }).textContent).toMatch(/^Or/);
  expect(screen.queryByRole("button", { name: "Check again" })).toBeNull();
});

it("offers to reload when the server adds an expired sign-in to another wait", async () => {
  await open("alsoPaused", (v) => (v.says = ["app", "Your files are being checked. Your sign-in to Databricks has expired, so this is paused. Reload the page to go on."]));
  expect(within(desk()).getByRole("button", { name: "Reload the page" })).toBeTruthy();
});

it("offers to reload when the sign-in has expired, and says nothing about waiting", async () => {
  await open("signedOut");
  expect(within(desk()).getByRole("button", { name: "Reload the page" })).toBeTruthy();
  expect(within(desk()).queryByText(/updates by itself/)).toBeNull();
});

it("opens the logs last once two searches failed, unless they are what speaks against the item", () => {
  const ways = (states: string[], against = false) => {
    const v = view("behind");
    const row = { ...v.work[0], kind: "log_check" as const, file_id: null };
    v.work = states.map((state) => ({ ...row, state: state as typeof row.state }));
    const item = { ...v.items.find((i) => i.item_id === "connected.telemetry.sql")!, status: "open" as const };
    return waysFor(v, { ...item, evidence: against ? [noEvidence({ answer: "contradicts", source: "log" })] : [] });
  };
  expect(ways(["failed"])).toEqual(["log", "repo", "tell"]);
  expect(ways(["failed", "failed"])).toEqual(["repo", "log", "tell"]);
  expect(ways(["failed", "failed", "done"])).toEqual(["log", "repo", "tell"]);
  expect(ways(["failed", "failed"], true)[0]).toBe("log");
});
