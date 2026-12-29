import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import type { SeenSecret } from "../api/validations";
import { FloorShell } from "../floor/FloorShell";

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

describe("a token in a file of the package", () => {
  it("stops the approval, names the file and the place, and each word of the partner frees one place", async () => {
    const v = open("review", place(), place({ file_id: "diagram1", name: "architecture.png", start_s: null, looks_like: "a password" }));
    const said = (await box()).textContent!;
    expect(said).toContain("2 places in your files look like a password or a token. This package cannot be approved or sent like this.");
    expect(said).toContain("acme-sync-demo.mp4 at 1:12 looks like a Databricks token.");
    expect(said).toContain("architecture.png looks like a password.");
    expect(said).toMatch(/hide it, remove the file here and upload the new one.*make the token or password invalid.*does not take it out/);
    expect(approve().disabled).toBe(true);
    expect(screen.getByText(/^First remove the file, or say that it is not a real one/)).toBeTruthy();

    await press("I looked, it is not a real one: acme-sync-demo.mp4 at 1:12");
    // The same button takes it back, and the keyboard is still on it
    const back = await screen.findByRole("button", { name: "Take that back: acme-sync-demo.mp4 at 1:12" });
    expect(document.activeElement).toBe(back);
    // Their own answer is no surprise: the page has the new package, with the part marked
    expect(screen.queryByText(/Something changed since you opened this/)).toBeNull();
    expect(document.querySelector('[data-part="files"]')!.textContent).toContain("You said that it is not a real one: what at 1:12 looks like a Databricks token.");
    expect((await box()).textContent).toContain("One place in your files looks");
    expect(approve().disabled).toBe(true);
    await press(/^I looked, .*architecture.png$/);
    await waitFor(() => expect(approve().disabled).toBe(false));
    expect((await box()).textContent).toContain("You looked at every place");
    await press("Approve this package");
    await screen.findByRole("button", { name: "Hold to send" });

    await press(/^Take that back: acme/);
    await waitFor(() => expect(approve().disabled).toBe(true));
    expect(v.seen!.map((s) => s.not_real)).toEqual([false, true]);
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
    expect(screen.getByText(/^You approved this before we found that/)).toBeTruthy();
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
