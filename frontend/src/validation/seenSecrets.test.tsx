import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import type { SeenSecret } from "../api/validations";
import { FloorShell } from "../floor/FloorShell";
import { IF_REAL } from "./SeenSecrets";

// A token that a reader saw in a file, at the package (#510), through the real client on the fake.

const place = (over: Partial<SeenSecret> = {}): SeenSecret => ({
  file_id: "demo1", name: "acme-sync-demo.mp4", start_s: 72, page: null, kinds: ["databricks_pat"], looks_like: "a Databricks token", not_real: false, ...over,
});
const open = (id: string, ...seen: SeenSecret[]) => {
  const api = createFakeApi("validations");
  const v = api.fake.world.validations.list.find((one) => one.id === id)!;
  v.seen = seen;
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  return v;
};
const box = () => screen.findByRole("region", { name: "Passwords or tokens in your files" });
const press = async (name: string | RegExp) => {
  const found = await screen.findByRole("button", { name });
  found.focus();
  await act(async () => fireEvent.click(found));
};
const approve = () => screen.getByRole<HTMLButtonElement>("button", { name: "Approve this package" });

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

describe("a token in a file, before there is a package to approve", () => {
  const row = async () => (await screen.findByText("acme-sync-demo.mp4", { selector: ".fp-val-file-name" })).closest("li")!;

  it("is told in the step and beside its own file, with the place and what to do", async () => {
    open("points", place(), place({ start_s: 80, kinds: ["labelled_password"], looks_like: "a password" }), place({ start_s: 90, not_real: true }));
    expect((await row()).textContent).toContain(`This file seems to show a Databricks token at 1:12, and a password or a token in 1 more place. ${IF_REAL}`);
    expect(screen.getByRole("heading", { level: 3, name: /^One of your files seems to show a password or a token\. .* Confirm what the demo shows/ })).toBeTruthy();
    expect(screen.getByText("architecture.png", { selector: ".fp-val-file-name" }).closest("li")!.textContent).not.toContain("seems to show");
  });

  it("names a page without a loose comma, and is gone with the partner's word", async () => {
    open("points", place({ start_s: null, page: 3 }));
    expect((await row()).textContent).toContain("a Databricks token, on or near page 3. If it is real");
    cleanup();
    open("points", place({ not_real: true }));
    expect((await row()).textContent).not.toContain("seems to show");
  });
});

describe("a token in a file of the package", () => {
  it("stops the approval, names the file and the place, and each word of the partner frees one place", async () => {
    const v = open("review", place(), place({ file_id: "diagram1", name: "architecture.png", start_s: null, looks_like: "a password" }));
    const said = (await box()).textContent!;
    expect(said).toContain("2 places in your files look like a password or a token, so this package cannot be approved or sent.");
    expect(said).toContain("acme-sync-demo.mp4 at 1:12 looks like a Databricks token.");
    expect(said).toContain("architecture.png looks like a password.");
    expect(said).toContain(IF_REAL);
    expect(screen.getByRole("heading", { level: 3, name: /^One of your files seems to show/ })).toBeTruthy();
    expect(approve().disabled).toBe(true);
    expect(screen.getByText(/^First answer for each place/)).toBeTruthy();

    await press("I looked, it is not a real one: acme-sync-demo.mp4 at 1:12");
    // The same button takes it back, the keyboard is still on it, and Remove comes after it, never in its place
    const back = await screen.findByRole("button", { name: "Take that back: acme-sync-demo.mp4 at 1:12" });
    expect(document.activeElement).toBe(back);
    for (const row of (await box()).querySelectorAll("li .fp-val-row")) expect(row.firstElementChild!.textContent).toMatch(/^(Take that back|I looked)/);
    // What is above the button is the same with either answer
    expect(back.closest("li")!.firstElementChild!.textContent).toBe("acme-sync-demo.mp4 at 1:12 looks like a Databricks token.");
    expect(back.nextElementSibling!.textContent).toBe("You said that it is not a real one.");
    // Their own answer is no surprise: the page has the new package, with the part marked
    expect(screen.queryByText(/Something changed since you opened this/)).toBeNull();
    expect(document.querySelector('[data-part="files"]')!.textContent).toContain("What at 1:12 looks like a Databricks token: you said that it is not a real one.");
    expect((await box()).textContent).toContain("One place in your files looks");
    expect(approve().disabled).toBe(true);
    await press(/^I looked, .*architecture.png$/);
    await waitFor(() => expect(approve().disabled).toBe(false));
    expect((await box()).textContent).toContain("You said that what the app found in your files is not a real password or token.");
    await press("Approve this package");
    await screen.findByRole("button", { name: "Hold to send" });

    await press(/^Take that back: acme/);
    await waitFor(() => expect(approve().disabled).toBe(true));
    expect(v.seen!.map((s) => s.not_real)).toEqual([false, true]);
  });

  it("is one line for each place, with the fourth and on folded, in the same order after an answer", async () => {
    open("review", ...[1, 2, 3, 4, 5].map((n) => place({ start_s: n })));
    const rows = async () => [...(await box()).querySelectorAll("li strong")].map((s) => s.parentElement!.textContent!.replace(/.* at (\S+) .*/, "$1"));
    const fold = (await box()).querySelector("details details")! as HTMLDetailsElement;
    expect([fold.open, fold.querySelectorAll("li").length, fold.querySelector("summary")!.textContent]).toEqual([false, 2, "and 2 more, 2 without your answer"]);
    await press(/^I looked, .* at 0:02$/);
    await screen.findByRole("button", { name: /^Take that back/ });
    expect(await rows()).toEqual(["0:01", "0:02", "0:03", "0:04", "0:05"]);
  });

  it("is folded for whoever comes to it answered, and stays open for whoever answers here", async () => {
    open("review", place());
    const places = async () => (await box()).querySelector<HTMLDetailsElement>("details")!;
    expect((await box()).textContent).toContain("First look through your pictures");
    await press(/^I looked/);
    await screen.findByRole("button", { name: /^Take that back/ });
    expect((await places()).open).toBe(true);
    expect(document.querySelector(".fp-val-changed")).toBeNull(); // their own answer
    await press(/^Describe/);
    cleanup();
    open("review", place({ not_real: true }));
    expect((await places()).open).toBe(false);
    expect((await places()).querySelector("summary")!.hidden).toBe(false);
    expect(screen.getAllByText(/^First look through/)).toHaveLength(1);
  });

  it("goes with its file", async () => {
    const v = open("review", place({ file_id: "diagram1", name: "architecture.png", start_s: null }));
    const row = within(await box());
    await act(async () => fireEvent.click(row.getByRole("button", { name: "Remove architecture.png" })));
    await act(async () => fireEvent.click(row.getByRole("button", { name: "Confirm remove" })));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Passwords or tokens in your files" })).toBeNull());
    expect(v.files.find((f) => f.file_id === "diagram1")!.state).toBe("removed");
  });

  it("holds back a package that was approved before the app looked, and says so", async () => {
    open("approved", place({ start_s: null, page: 3 }));
    expect((await box()).textContent).toContain("acme-sync-demo.mp4, on or near page 3, looks like a Databricks token.");
    expect(screen.getByText(/^You approved this before the app found that/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Hold to send" })).toBeNull();
    await press(/^I looked/);
    await waitFor(() => expect(approve().disabled).toBe(false));
  });

  it("is not there when nothing was seen", async () => {
    open("review");
    await screen.findByRole("button", { name: "Approve this package" });
    expect(screen.queryByRole("region", { name: "Passwords or tokens in your files" })).toBeNull();
  });
});
