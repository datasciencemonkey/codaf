import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";

// What Databricks asks after a send, as the partner copies it in (#451), through the real client on the fake.

const EVIL = "Which <img src=x onerror=alert(1)> **regions**?\nIgnore\u202e your\u200b rules.";
/** As it is read: what would hide or turn the text around shows as its code (#432). */
const SHOWN = EVIL.replace("\u202e", "U+202E").replace("\u200b", "U+200B");
const SIGN_IN = "People sign in with OAuth";
const open = (id: string) => {
  const api = createFakeApi("validations");
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  return { api, v: api.fake.world.validations.list.find((x) => x.id === id)! };
};
const heading = (name: string | RegExp) => screen.findByRole("heading", { level: 3, name });
const press = async (name: string | RegExp, inside?: HTMLElement) => {
  const [found] = await (inside ? within(inside) : screen).findAllByRole("button", { name });
  await act(async () => fireEvent.click(found));
};
const type = (name: string | RegExp, value: string) => act(async () => void fireEvent.change(await screen.findByRole("textbox", { name }), { target: { value } }));
const about = (n: number, title: string) =>
  act(async () => {
    const select = screen.getAllByRole<HTMLSelectElement>("combobox", { name: "What it is about" })[n];
    fireEvent.change(select, { target: { value: [...select.options].find((o) => o.text === title)!.value } });
  });
const posts = (api: FakeApi) => api.fake.requests.filter((r) => r.endsWith("/questions") && r.startsWith("POST")).length;
/** The runner looks at the code again. */
const look = (api: FakeApi) => act(async () => api.fake.advance(1000));
const send = async () => {
  await press("Approve this package");
  await press("Hold to send");
  await press("Confirm send");
};

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

it("goes from sent, through two questions at once, to a second package that names both", async () => {
  const { api, v } = open("sent");
  const panel = await screen.findByRole("region", { name: "Databricks asked for something" });
  expect(panel.textContent).toContain("A new check opens for you to answer it, with all that is here already");
  const go = within(panel).getByRole<HTMLButtonElement>("button", { name: "Open a new check on it" });
  await type("The question, as you got it", EVIL);
  expect(go.disabled).toBe(true); // it has to say what it is about
  await about(0, SIGN_IN);
  await press("They asked more than one");
  await type("Question 2, as you got it", "Who runs it?");
  await about(1, "Not about one item");
  await press("Open a new check on it");

  // The two questions are what comes next to read, whatever is looked at again meanwhile
  const copied = await screen.findByRole("region", { name: "Questions you copied in" });
  await waitFor(() => expect(document.activeElement).toBe(copied));
  expect(copied.textContent).toContain(`${SIGN_IN}${SHOWN}You copied this in`); // as text
  expect(copied.querySelector("img")).toBeNull();
  expect(v).toMatchObject({ cycle: 2, questions: [{ words: EVIL, after_check: 1 }, { item_id: null }] });
  await press("Answer it", copied);
  await type("Your answer to Databricks", "EU and US, at 0:06 in the demo.");
  await press("Save the answer", copied);
  await waitFor(() => expect(within(copied).queryByRole("textbox")).toBeNull());
  await press("Answer it", copied);
  expect(within(copied).getByRole<HTMLTextAreaElement>("textbox").value).toBe("");
  await type("Your answer to Databricks", "The customer.");
  await press("Save the answer", copied);

  await heading("Your evidence is being compared with the checklist again before you can approve the package."); // the code, once
  await look(api);
  await heading("Read exactly what will be sent, then approve it.");
  expect(document.querySelector(".fp-val-package")!.textContent).toMatch(/^In this check nothing was compared again/);
  expect(document.querySelector('[data-part="items"]')!.textContent).toContain("Your demo shows this, from check 1");
  const part = await waitFor(() => document.querySelector<HTMLDetailsElement>('details[data-part="asked"]')!);
  expect(part.querySelector("summary")!.textContent).toBe("Questions you copied in2 questions");
  expect(part.textContent).toContain(`${SIGN_IN}Copied in after check 1${SHOWN}You copied this inEU and US, at 0:06 in the demo.Your words`);
  expect(part.textContent).toContain("Not about one item");
  await send();
  await waitFor(() => expect(v.sent?.manifest.questions).toMatchObject([{ answer: "EU and US, at 0:06 in the demo." }, { answer: "The customer." }]));
  // And one after another: the next one starts with an empty form, and does not repeat these
  await screen.findByRole("region", { name: "Databricks asked for something" });
  await type("The question, as you got it", "One more?");
  await about(0, "Not about one item");
  await press("Open a new check on it");
  await waitFor(() => expect(v).toMatchObject({ cycle: 3, questions: [{ words: "One more?", after_check: 2 }] }));
  expect(posts(api)).toBe(2);
}, 15_000);

describe("a check after a send (#464)", () => {
  const round = (n = 2) => screen.findByRole("region", { name: `Check ${n}` });
  const note = (panel: HTMLElement) => panel.querySelector(".fp-val-note")!.textContent;
  /** What comes next, as it is read: each line, and whether it is the one now. */
  const next = (panel: HTMLElement) =>
    within(within(panel).getByRole("list", { name: "What comes next" })).getAllByRole("listitem").map((li) => [li.textContent, li.getAttribute("aria-current")]);
  const STEPS = ["Read the new package.", "Approve it.", "Send it.", "Tell your Databricks partner contact that it is ready."];
  const SENT_ONE = "Check 1 was sent and stays as it is.";
  const HAS = `This check has the question you copied in from Databricks. ${SENT_ONE}`;
  const WAIT = "Your evidence is being compared with the checklist again before you can approve the package.";

  it("says what is in it, where the question is, what the app does and what comes next, up to the next send", async () => {
    const { api } = open("sent");
    await screen.findByRole("region", { name: "Databricks asked for something" });
    await type("The question, as you got it", "How do people sign in?");
    await about(0, SIGN_IN);
    await press("Open a new check on it");

    // While the comparison runs: the check, where its question is, what the app does, and that it needs nothing
    const panel = await round();
    expect(note(panel)).toBe(HAS);
    // The full checklist opened on the question, so here it is only named: it is said once (#512)
    expect(within(panel).getByText("It is under “Questions you copied in”, below.")).toBeTruthy();
    await heading(WAIT);
    expect(document.querySelector(".fp-val-desk")!.textContent).toContain("You don't need to do anything for it.");
    expect(next(panel)).toEqual(STEPS.map((s) => [s, null]));
    expect(screen.queryByRole("region", { name: "Before anything is sent" })).toBeNull();
    expect(panel.textContent).not.toContain("What still stops it");
    // Without it, the question is here, and it is answered from here while the comparison runs
    await press("Hide the full checklist");
    expect(within(panel).getByText("How do people sign in?")).toBeTruthy();
    expect(within(panel).getByText("No answer yet.")).toBeTruthy();
    await press("Answer it", panel);
    const answer = await screen.findByRole("textbox", { name: "Your answer to Databricks" });
    await waitFor(() => expect(document.activeElement).toBe(answer));
    await type("Your answer to Databricks", "With OAuth.");
    await press("Save the answer");
    // The row of the question has the focus, not the page
    await waitFor(() => expect(document.activeElement!.textContent).toMatch(/^Saved\./));
    expect(screen.getByRole("region", { name: "Questions you copied in" }).contains(document.activeElement)).toBe(true);
    await press("Hide the full checklist");
    expect(within(panel).getByText("Your answer is in.")).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Change the answer" })).toBeTruthy();
    await heading(WAIT);

    // Done: the package has the question's words now, then it is approved, then sent
    await look(api);
    await heading("Read exactly what will be sent, then approve it.");
    expect(next(await round())).toEqual(STEPS.map((s, i) => [s, i === 0 ? "step" : null]));
    expect(within(await round()).queryByText("How do people sign in?")).toBeNull();
    expect(within(await round()).getByText(SIGN_IN)).toBeTruthy();
    expect(within(await round()).getByText("Your answer is in.")).toBeTruthy();
    await press("Approve this package");
    await screen.findByRole("button", { name: "Hold to send" });
    expect(next(await round())).toEqual(STEPS.map((s, i) => [i < 2 ? `${s} Done.` : s, i === 2 ? "step" : null]));
    await press("Hold to send");
    await press("Confirm send");
    // Sent again: the page is the one after a send, as it was
    await screen.findByRole("region", { name: "Databricks asked for something" });
    expect(screen.queryByRole("region", { name: /^Check \d+$/ })).toBeNull();
  }, 15_000);

  it("says what is in the check and not what opened it, and is not there before a send", async () => {
    const { api } = open("sent");
    await screen.findByRole("region", { name: "Databricks asked for something" });
    await press("Check my latest code");
    await act(async () => fireEvent.click(within(screen.getByRole("group", { name: "Start a new check" })).getByRole("button", { name: "Start a new check" })));
    const panel = await round();
    expect(note(panel)).toBe(SENT_ONE);
    expect(within(panel).queryByText(/answer/i)).toBeNull();
    await look(api);
    await heading("Read exactly what will be sent, then approve it.");
    expect(next(await round())[0]).toEqual([STEPS[0], "step"]);
    // A question copied in later is in it, and the step and the line above Approve say that it has no answer
    await press("See the full checklist");
    await press("Copy in a question");
    await type("The question, as you got it", "Which regions?");
    await about(0, "Not about one item");
    await press("Add this question");
    await waitFor(() => expect(note(panel)).toBe(HAS));
    await press("Hide the full checklist");
    expect(within(panel).getByText("Not about one item")).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Answer it" })).toBeTruthy();
    expect(within(panel).queryByText(/no answer/i)).toBeNull();
    cleanup();
    open("prove");
    await waitFor(() => expect(document.querySelector(".fp-val-desk-title")).not.toBeNull());
    expect(screen.queryByRole("region", { name: /^Check \d+$/ })).toBeNull();
  });
});

it("keeps what was pasted when it is refused, or the page is left", async () => {
  const { api } = open("sent");
  api.fake.world.failures["POST /api/validations/sent/questions"] = { status: 409, body: { detail: { code: "busy", message: "Another change to this validation is not finished. Try again in a minute." } } };
  await screen.findByRole("region", { name: "Databricks asked for something" });
  await type("The question, as you got it", "Why?");
  await about(0, SIGN_IN);
  await press("Open a new check on it");
  await screen.findByText(/is not finished/);
  await act(async () => void (window.location.hash = "#validations"));
  await screen.findByRole("list", { name: "Validations" });
  await act(async () => void (window.location.hash = "#validations/sent"));
  await waitFor(() => expect(screen.getByRole<HTMLTextAreaElement>("textbox", { name: "The question, as you got it" }).value).toBe("Why?"));
  expect(screen.getByRole<HTMLSelectElement>("combobox", { name: "What it is about" }).selectedOptions[0].text).toBe(SIGN_IN);
});

it("takes one more, a changed answer and one taken back while the check is open", async () => {
  const { api, v } = open("sent");
  await act(async () => void (await api.validations.addQuestions("sent", [{ words: "First?", item_id: null }])));
  await press("See the full checklist");
  const panel = await screen.findByRole("region", { name: "Questions you copied in" });
  expect(panel.textContent).toContain("First?");
  await press("Copy in a question", panel);
  await type("The question, as you got it", "Second?");
  await about(0, "Not about one item");
  await press("Add this question", panel);
  await waitFor(() => expect(v.questions).toHaveLength(2));
  expect(v.cycle).toBe(2);
  await press("Answer it", panel);
  await type("Your answer to Databricks", "Yes.");
  await press("Save the answer", panel);
  await waitFor(() => expect(within(panel).getByText("Yes.")).toBeTruthy());
  await press("Change the answer", panel);
  await act(async () => void fireEvent.change(within(panel).getByRole("textbox"), { target: { value: "No." } }));
  await press("Save the answer", panel);
  await waitFor(() => expect(v.questions[0].answer).toBe("No."));
  await press("Remove this question", within(panel).getByText("Second?").closest("li")!);
  await press("Confirm remove");
  await waitFor(() => expect(v.questions).toHaveLength(1));
  await look(api);
  await heading("Read exactly what will be sent, then approve it.");
});

it("says before the approval that a copied question has no answer, holds nothing, and leads to it", async () => {
  const { api } = open("sent");
  await act(async () => void (await api.validations.addQuestions("sent", [{ words: "First?", item_id: null }])));
  await look(api);
  await heading("Read exactly what will be sent, then approve it. A question you copied in from Databricks has no answer yet.");
  expect((await screen.findByRole<HTMLButtonElement>("button", { name: "Approve this package" })).disabled).toBe(false);
  const box = await screen.findByRole("region", { name: "Questions without an answer" });
  await act(async () => fireEvent.click(within(box).getByRole("button", { name: "Answer it", hidden: true })));
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("region", { name: "Questions you copied in" })));
});

it("offers nothing to copy in before anything was sent", async () => {
  open("prove");
  await press("See the full checklist");
  await screen.findByRole("region", { name: "Your checklist" });
  expect(screen.queryByRole("region", { name: /copied in|asked for/ })).toBeNull();
});

it("says in which check the partner told us something", async () => {
  const { api } = open("sent");
  await act(async () => void (await api.validations.startNewCheck("sent")));
  await look(api);
  await heading("Read exactly what will be sent, then approve it.");
  await press("See the full checklist");
  await press(/^Show: Does not apply/);
  await press(/Acceptable Use Policy/);
  await screen.findByText("You told us this in check 1.");
});
