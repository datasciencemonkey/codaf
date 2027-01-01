import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useLayoutEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { type FakeValidation } from "../api/fake/validations.fake";
import { ApiError } from "../api/views";
import { FloorShell } from "../floor/FloorShell";
import { ACCEPT } from "./InterviewCard";
import { choose, useChoices } from "./unsaved";
import { SENT } from "./words";
import { ON_ITS_WAY_MS } from "./UnseenList";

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
    await waitFor(() => expect(document.querySelector(".fp-val-stepcard")?.textContent).toContain(why)); // in an effect after the page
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
  const press = async (name: string) => click(await desk().findByRole("button", { name }));
  await press("I told them");
  await heading(/^You said that you told Databricks/);
  expect(desk().getByText("Nothing needs you now")).toBeTruthy();
  expect(desk().getByRole("button", { name: "Download the package" })).toBeTruthy();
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

it("shows a choice that was made before the page listens for choices", () => {
  const Shown = () => {
    const chosen = useChoices("early");
    useLayoutEffect(() => choose("early", "f", false, "form"), []); // drawn, and its effects have not run
    return <p>{String(chosen.f?.value)}</p>;
  };
  render(<Shown />);
  expect(screen.getByText("false")).toBeTruthy();
});

describe("something that is not saved, when the check moves on by itself", () => {
  const line = () => document.querySelector<HTMLElement>(".fp-val-toast[data-tone=warn]");
  const press = async (name: string, root: HTMLElement = document.body) => click(within(root).getByRole("button", { name }));
  const showList = async () => click(await screen.findByRole("button", { name: "See the full checklist" }));
  const hideList = () => press("Hide the full checklist");
  const TITLE = "SQL connections carry your User-Agent";
  /** Written in the item's row of the full checklist, and not saved. */
  const writeInRow = async () => {
    await showList();
    fireEvent.click(document.querySelector('[data-group=todo] [aria-label^="Show "]')!);
    await click(screen.getByRole("button", { name: new RegExp(`^${TITLE}`) }));
    await press("Tell us instead");
    type(screen.getByLabelText("In your own words"), "See page 3.");
    type(screen.getByLabelText(/^Who supplied/), "Dana");
  };

  it("keeps the full checklist as it is while a check moves the stage, with what was typed in it", async () => {
    const { api, v } = open("prove", "validations");
    await writeInRow();
    const words = screen.getByLabelText<HTMLTextAreaElement>("In your own words");
    const running = { work_id: "w", kind: "match_evidence", state: "running", waiting_for: null, file_id: "demo1", error_code: null, needs: null, failed_items: null, tries_again_at: null, updated_at: "2026-12-27T15:00:00Z" } as const;
    await movesOn(() => void v.work.push({ ...running }));
    await heading("Your evidence is being compared with the checklist.");
    expect(stage()).toBe("Review");
    await movesOn(() => (v.work = []));
    await movesOn(() => (v.files = v.files.filter((f) => f.kind !== "diagram")));
    await heading("Upload an architecture diagram of the integration.");
    expect(words.isConnected && words.value).toBe("See page 3.");
    await press("Save what you said");
    await waitFor(() => expect(stage()).toBe("Show"));
    expect((await api.validations.get("prove")).items.find((i) => i.title === TITLE)!.status).toBe("claimed");
    expect(screen.getByRole("region", { name: "Your checklist" })).toBeTruthy();
  });

  it("names what was in a row once the checklist is hidden, above Approve, and leads back to it", async () => {
    open("prove", "validations");
    await writeInRow();
    expect(line()).toBeNull(); // it is on screen
    await hideList();
    expect(line()!.textContent).toMatch(new RegExp(`^You wrote something for “${TITLE}” and did not save it\\.`));
    const approve = await screen.findByRole("button", { name: "Approve this package" });
    expect(line()!.compareDocumentPosition(approve)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    await press("Go to it", line()!);
    const words = await screen.findByLabelText<HTMLTextAreaElement>("In your own words");
    expect([words.value, screen.getByLabelText<HTMLInputElement>(/^Who supplied/).value]).toEqual(["See page 3.", "Dana"]);
    await waitFor(() => expect(document.activeElement).toBe(words));
    expect(line()).toBeNull();
    // On a page that is opened anew
    await hideList();
    await go("#validations");
    await go("#validations/prove");
    await screen.findByRole("button", { name: "Approve this package" });
    await press("Go to it", line()!);
    await screen.findByLabelText("In your own words");
    await press("Save what you said");
    await waitFor(() => expect(screen.queryByLabelText("In your own words")).toBeNull());
    expect(line()).toBeNull();
    await waitFor(() => expect(document.activeElement!.id).toBe("val-next")); // the way on is far above
  });

  it("goes back to the step after a save that the line led to, and never while something else is being written", async () => {
    open("prove", "validations", (v) => delete v.facts.uses_jdbc);
    await writeInRow();
    await hideList();
    await press("Go to it", line()!);
    await screen.findByLabelText("In your own words");
    fireEvent.click((await screen.findAllByRole("radio", { name: "No" }))[0]);
    const why = await screen.findByLabelText<HTMLInputElement>(/^Why not/);
    await press("Save what you said");
    act(() => why.focus());
    await waitFor(() => expect(screen.queryByLabelText("In your own words")).toBeNull());
    await act(async () => new Promise((over) => setTimeout(over, 20)));
    expect(document.activeElement).toBe(why);
    type(why, "It only reads.");
    const save = within(why.closest("form")!).getByRole("button", { name: /^Save/ });
    act(() => save.focus());
    await click(save);
    await waitFor(() => expect(document.activeElement!.id).toBe("val-next"));
  });

  it.each([["with text in it", "how do I"], ["still empty", ""]])("leaves the focus in the chat box while a slow save is answered: %s", async (_how, words) => {
    const { api } = open("prove", "validations");
    await writeInRow();
    await hideList();
    let answer = () => {};
    const save = api.validations.claim;
    vi.spyOn(api.validations, "claim").mockImplementationOnce(async (...a) => {
      await new Promise<void>((done) => (answer = done));
      return save(...a);
    });
    await press("Go to it", line()!);
    await click(await screen.findByRole("button", { name: "Save what you said" }));
    const chat = screen.getByPlaceholderText<HTMLTextAreaElement>("Ask the agent…");
    act(() => chat.focus());
    if (words) type(chat, words);
    await act(async () => answer());
    await waitFor(() => expect(screen.queryByLabelText("In your own words")).toBeNull());
    await act(async () => new Promise((over) => setTimeout(over, 20)));
    expect([document.activeElement, chat.value]).toEqual([chat, words]);
  });

  it.each([["Share your code", "A public GitHub repository", "acme/other", "your code"], ["Share your logs", /^The User-Agent your product sends/, "Acme_Other/2", "your logs"]])(
    "names what was typed under %s, and leads back to it", async (button, label, text, what) => {
      open("prove", "validations", (v) => (v.userAgent = null));
      await showList();
      await press(button);
      type(screen.getByLabelText(label), text);
      await hideList();
      expect(line()!.textContent).toContain(`You wrote something for ${what}`);
      await press("Go to it", line()!);
      expect((await screen.findByLabelText<HTMLInputElement>(label)).value).toBe(text);
      expect(line()).toBeNull();
      await hideList();
      await press("Leave it", line()!);
      expect(line()).toBeNull();
    });

  it("holds the stage for a text from before a reload that nobody has touched since", async () => {
    window.sessionStorage.setItem("pf-val-draft:diagram:card", JSON.stringify({ description: "It writes tables too." }));
    const { v } = open("diagram", "validations", (v) => (v.track = "connected_isv"));
    await screen.findByRole("region", { name: "Your demo" });
    await click(screen.getByRole("button", { name: /^Describe/ }));
    expect((await screen.findByLabelText<HTMLTextAreaElement>(/^What it does with Databricks/)).value).toBe("It writes tables too.");
    await movesOn(() => v.files.push({ ...v.files[0], file_id: "plan", kind: "diagram", name: "plan.png" }));
    await waitFor(() => expect(document.querySelector(".fp-val-station-btn[aria-current=step]")!.textContent).toMatch(/^Review/));
    expect(stage()).toBe("Describe");
    await click(screen.getByRole("button", { name: /^Review/ }));
    expect(line()!.textContent).toContain("You changed what your product does and did not accept it yet.");
  });

  it("puts what is in a form on the list of the page that comes after a reload", async () => {
    open("prove", "validations");
    await writeInRow();
    window.dispatchEvent(new Event("pagehide"));
    const listed = JSON.parse(window.sessionStorage.getItem("pf-val-left:prove")!) as { name: string; place: { kind: string } }[];
    expect(listed.map((k) => k.place.kind)).toEqual(["item", "item"]); // the words, and who supplied them
    expect(line()).toBeNull(); // this page still has the form
  });

  it.each([
    ["the reply comes late", false],
    ["it gets lost", true],
  ])("says nothing of what is being saved when the page moves on before the reply: %s", async (_how, refused) => {
    const { api } = open("describe", "validations");
    let answer = () => {};
    const save = api.validations.confirmInterview;
    vi.spyOn(api.validations, "confirmInterview").mockImplementationOnce(async (...a) => {
      const saved = await save(...a);
      await new Promise<void>((done) => (answer = done));
      if (refused) throw new ApiError(504, "Gateway timeout");
      return saved;
    });
    type(await screen.findByLabelText(/^What it does with Databricks/), "It reads tables.");
    await click(screen.getByRole("radio", { name: /^MCP server/ }));
    await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: "Show the summary" }).disabled).toBe(false));
    await press("Show the summary");
    await screen.findByRole("button", { name: ACCEPT });
    await act(async () => new Promise((done) => setTimeout(done, ON_ITS_WAY_MS + 50))); // in sight long enough to count as read
    await press(ACCEPT);
    await heading(/^Upload a recording/); // from the signal, not from the reply
    expect(line()).toBeNull();
    await act(async () => answer());
    await act(async () => new Promise((done) => setTimeout(done, 5)));
    // Also when only the reply was lost: the card reads that it is stored
    await waitFor(() => expect([line(), Object.keys(window.sessionStorage)]).toEqual([null, []]));
  });

  it("never holds the page after a send, says that the text is not in the package, and is gone once it is given up", async () => {
    open("prove", "validations");
    await writeInRow();
    await hideList();
    await press("Approve this package");
    await click(await screen.findByRole("button", { name: "Hold to send" }));
    await press("Confirm send");
    await screen.findByRole("region", { name: "Databricks asked for something" });
    expect(stage()).toBe("Send");
    expect(line()!.textContent).toContain("It is not in your package.");
    expect(within(line()!).queryByRole("button", { name: "Go to it" })).toBeNull();
    await press("Leave it", line()!);
    expect(line()).toBeNull();
    expect(Object.keys(window.sessionStorage)).toEqual([]);
  });

  it("names a no that was chosen in the checklist once that is hidden, and leads back to it with its reason", async () => {
    open("question", "validationWaits");
    await showList();
    const question = screen.getAllByRole("radiogroup")[0];
    const asked = question.querySelector("p")!.textContent!;
    fireEvent.click(within(question).getByRole("radio", { name: "No" }));
    type(await screen.findByLabelText(/^Why not/), "It only reads.");
    await hideList();
    expect(line()!.textContent!.startsWith(`You chose No for “${asked}” and did not save it.`)).toBe(true);
    await press("Go to it", line()!);
    expect((await screen.findByLabelText<HTMLInputElement>(/^Why not/)).value).toBe("It only reads.");
    expect(line()).toBeNull();
    await press("Skip these");
    expect(line()).toBeNull();
  });

  it("keeps other words for a moment while another clip is being read", async () => {
    const { v } = open("points", "validations");
    await click(await screen.findByRole("button", { name: /^Change the words: Lists the catalogs/ }));
    type(screen.getByLabelText("What it really does here"), "Lists only some.");
    const clip = { work_id: "w", kind: "read_demo", state: "running", waiting_for: null, file_id: "demo1", error_code: null, needs: null, failed_items: null, tries_again_at: null, updated_at: "2026-12-27T15:00:00Z" } as const;
    await movesOn(() => void v.work.push({ ...clip }));
    await heading("Your demo is being read.");
    await movesOn(() => (v.work = []));
    expect(((await screen.findByLabelText("What it really does here")) as HTMLTextAreaElement).value).toBe("Lists only some.");
  });

  it.each([
    ["Show", "Your demo", "Add something we missed", "What your product does with Databricks"],
    ["Describe", "What your product does", "Change something", "What it does with Databricks, in your own words"],
    ["Describe", "What your product does", "Change something", "The User-Agent your product sends (optional)"],
  ])("stays in %s with an open form: %s, %s, %s", async (name, panel, button, label) => {
    const { v } = open("diagram", "validations", (v) => (v.track = "connected_isv"));
    await screen.findByRole("region", { name: "Your demo" });
    await click(screen.getByRole("button", { name: new RegExp(`^${name}`) }));
    await click(await within(screen.getByRole("region", { name: panel })).findByRole("button", { name: button }));
    type(screen.getByLabelText(label), "Acme_Other/2");
    await movesOn(() => v.files.push({ ...v.files[0], file_id: "plan", kind: "diagram", name: "plan.png" }));
    await waitFor(() => expect(document.querySelector(".fp-val-station-btn[aria-current=step]")!.textContent).toMatch(/^Review/));
    expect(stage()).toBe(name);
    expect((screen.getByLabelText(label) as HTMLInputElement).value).toBe("Acme_Other/2");
    await click(within(screen.getByRole("region", { name: panel })).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(stage()).toBe("Review"));
  });
});
