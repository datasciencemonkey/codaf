import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { noEvidence, type FakeValidation } from "../api/fake/validations.fake";
import { FloorShell } from "../floor/FloorShell";
import { SENT } from "./words";

// Where the next step let the partner down (#511): a refused first file, a send that nobody can take
// off the list, and answers that went when the check moved on by itself.

function open(id: string, scenario: "validations" | "validationWaits", change: (v: FakeValidation) => void = () => {}) {
  const api = createFakeApi(scenario);
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  change(v);
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  return { api, v };
}
const desk = () => within(document.querySelector<HTMLElement>(".fp-val-desk")!);
const stage = () => document.querySelector(".fp-val-station-btn[aria-pressed=true] .fp-val-station-name")!.textContent;
const heading = (words: RegExp | string) => screen.findByRole("heading", { level: 3, name: words });
const go = (hash: string) => act(async () => {
  window.history.replaceState(null, "", hash);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
});
const click = (el: HTMLElement) => act(async () => fireEvent.click(el));
const type = (el: HTMLElement, value: string) => fireEvent.change(el, { target: { value } });
/** Something finishes in the background, and the page hears of it. */
const movesOn = async (change: () => void) => {
  change();
  await act(async () => window.dispatchEvent(new Event("focus")));
};
/** Every item has what it needs, so the package is next. */
const allShown = (v: FakeValidation, ids: readonly string[]) => () =>
  ids.forEach((id) => (v.evidence[id] = ["demo", "diagram", "document", "repo", "log"].map((source) => noEvidence({ source: source as "demo" }))));

beforeEach(() => {
  window.localStorage.setItem("pf-view", "validation");
  window.sessionStorage.clear();
});
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

describe("a refused first file", () => {
  it.each([
    ["refused", "Choose a recording", "acme-first-take.mov: The video does not say how long it is."],
    ["refusedDiagram", "Choose a diagram", "plan.pdf: The PDF has a password."],
  ])("is named with its reason above the button, once: %s", async (id, choose, why) => {
    const { v } = open(id, "validationWaits");
    await heading(/could not be used\. Upload another/);
    const button = await desk().findByRole("button", { name: choose });
    const said = desk().getAllByText((_, el) => el?.className === "fp-val-error" && el.textContent!.startsWith(why))[0];
    expect(said.compareDocumentPosition(button)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    const reason = why.slice(why.indexOf(": ") + 2);
    expect(screen.getByRole("region", { name: "Your files" }).textContent).not.toContain(reason);
    expect(document.querySelector(".fp-val-stepcard")?.textContent).toContain(why);
    await go("#validations");
    await waitFor(() => expect(screen.getAllByText((_, el) => el?.tagName === "ARTICLE" && el.textContent!.includes(why))).toHaveLength(1));
    // With a good one there it is a line in the list of files, as before
    v.files.push({ ...v.files.at(-1)!, file_id: "good", name: "good", state: "received", reject_code: null });
    await go(`#validations/${id}`);
    await waitFor(() => expect(screen.getByRole("region", { name: "Your files" }).textContent).toContain(reason));
    expect(desk().queryByText(/could not be used/)).toBeNull();
  });
});

it("takes the partner's word that they told Databricks, and gives it back", async () => {
  const { v } = open("sent", "validations");
  await heading(SENT);
  const path = v.sent!.package_path!;
  const press = async (name: string) => click(await desk().findByRole("button", { name }));
  await press("I told them");
  await heading(/^You said that you told Databricks/);
  expect(desk().getByText("Nothing needs you now")).toBeTruthy();
  expect(desk().getByText(path)).toBeTruthy();
  expect(document.querySelector(".fp-val-desk .fp-next-action")).toBeNull(); // nothing to do, so no Lava
  expect(document.body.textContent).not.toMatch(/Databricks (has|is reviewing|received)|waiting for Databricks/i);
  await go("#validations");
  const row = (await screen.findByRole("link", { name: "Acme Classic" })).closest("article")!;
  expect(row.textContent).toContain("You said that you told Databricks");
  await go("#validations/sent");
  await press("I have not told them yet");
  await heading(SENT);
  expect(v.toldAt).toBeNull();
});

it("needs nobody once Databricks was told and nothing else is open", async () => {
  const api = createFakeApi("validations");
  api.fake.world.validations.list = api.fake.world.validations.list.filter((v) => v.id === "sent");
  api.fake.world.validations.list[0].toldAt = "2026-12-21T10:00:00Z";
  window.history.replaceState(null, "", "#validations");
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  await screen.findByText("Nothing needs you now");
});

describe("something that is not saved, when the check moves on by itself", () => {
  const ITEMS = (api: ReturnType<typeof open>["api"]) => api.validations.get("prove").then((v) => v.items.map((i) => i.item_id));

  it("keeps the stage until it is saved, with the step above already the next one", async () => {
    const { api, v } = open("prove", "validations", (v) => delete v.facts.uses_jdbc);
    const save = (await screen.findAllByRole("button", { name: "Save answers" }))[0];
    const form = within(save.closest("form")!);
    const [first] = form.getAllByRole("radiogroup");
    fireEvent.click(within(first).getByRole("radio", { name: "No" }));
    type(form.getByLabelText(/^Why not/), "It only reads.");
    await movesOn(allShown(v, await ITEMS(api)));
    await heading(/^Read exactly what will be sent/);
    expect(stage()).toBe("Prove");
    expect((form.getByLabelText(/^Why not/) as HTMLInputElement).value).toBe("It only reads.");
    await click(save);
    await waitFor(() => expect(stage()).toBe("Review"));
    expect(Object.values(v.facts).map((f) => f.reason)).toContain("It only reads.");
  });

  it("goes on below with the choice and the reason that were in the step", async () => {
    const { api, v } = open("question", "validationWaits");
    await heading(/^Answer this first/);
    const question = desk().getByRole("radiogroup");
    fireEvent.click(within(question).getByRole("radio", { name: "No" }));
    type(desk().getByLabelText(/^Why not/), "A person starts it.");
    const all = (await api.validations.get("question")).items.map((i) => i.item_id);
    await movesOn(allShown(v, all));
    await heading(/^Read exactly what will be sent/);
    expect(stage()).toBe("Prove");
    const below = within(screen.getByRole("region", { name: "Make your list shorter" }));
    const why = below.getByLabelText(/^Why not/) as HTMLInputElement;
    expect(why.value).toBe("A person starts it.");
    const before = Object.keys(v.facts).length;
    await click(within(why.closest("form")!).getByRole("button", { name: /^Save/ }));
    await waitFor(() => expect(Object.keys(v.facts)).toHaveLength(before + 1));
    expect(Object.values(v.facts).at(-1)).toMatchObject({ value: false, reason: "A person starts it." });
    await waitFor(() => expect(stage()).toBe("Review"));
  });

  it("keeps what was typed to show an item, wherever that form is next", async () => {
    const { api, v } = open("prove", "validations");
    await heading(/^Show more for this item/);
    await click(desk().getByRole("button", { name: "Tell us instead" }));
    type(desk().getByLabelText("In your own words"), "See page 3.");
    type(desk().getByLabelText(/^Who supplied/), "Dana");
    const before = { ...v.evidence };
    await movesOn(allShown(v, await ITEMS(api)));
    await heading(/^Read exactly what will be sent/);
    expect(stage()).toBe("Prove");
    // By the partner's own press the page goes where they want, and it is still there when they come back
    await click(screen.getByRole("button", { name: /^Review/ }));
    expect(stage()).toBe("Review");
    await movesOn(() => (v.evidence = before));
    await heading(/^Show more for this item/);
    await click(desk().getByRole("button", { name: "Tell us instead" }));
    expect((desk().getByLabelText("In your own words") as HTMLTextAreaElement).value).toBe("See page 3.");
    expect((desk().getByLabelText(/^Who supplied/) as HTMLInputElement).value).toBe("Dana");
  });

  it("keeps other words for a moment while another clip is being read", async () => {
    const { v } = open("points", "validations");
    await click(await screen.findByRole("button", { name: "Change the words" }));
    type(screen.getByLabelText("What it really does here"), "Lists only some.");
    const clip = { work_id: "w", kind: "read_demo", state: "running", waiting_for: null, file_id: "demo1", error_code: null, needs: null, failed_items: null, tries_again_at: null, updated_at: "2026-12-27T15:00:00Z" } as const;
    await movesOn(() => void v.work.push({ ...clip }));
    await heading("Your demo is being read.");
    await movesOn(() => (v.work = []));
    expect(((await screen.findByLabelText("What it really does here")) as HTMLTextAreaElement).value).toBe("Lists only some.");
  });

  it.each([
    ["Show", "Your demo", "Add something we missed", "What your product does with Databricks"],
    ["Describe", "Your description", "Change it", "What it does with Databricks"],
    ["Describe", "Your description", "Change it", "The User-Agent your product sends"],
  ])("stays in %s with an open form: %s, %s, %s", async (name, panel, button, label) => {
    const { v } = open("type", "validations");
    await screen.findByRole("region", { name: "Your demo" });
    await click(screen.getByRole("button", { name: new RegExp(`^${name}`) }));
    await click(within(screen.getByRole("region", { name: panel })).getByRole("button", { name: button }));
    type(screen.getByLabelText(label), "Acme_Other/2");
    await movesOn(() => (v.track = "connected_isv"));
    await waitFor(() => expect(document.querySelector(".fp-val-station-btn[aria-current=step]")!.textContent).toMatch(/^Prove/));
    expect(stage()).toBe(name);
    expect((screen.getByLabelText(label) as HTMLInputElement).value).toBe("Acme_Other/2");
    await click(within(screen.getByRole("region", { name: panel })).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(stage()).toBe("Prove"));
  });
});
