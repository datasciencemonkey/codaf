import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { LIST_WORDS } from "../api/fake/interview.fake";
import { ApiError } from "../api/views";
import { FloorShell } from "../floor/FloorShell";
import { ACCEPT, ACCEPT_TEXTS, JUST_CONFIRMING, TAKEN_OUT } from "./InterviewCard";
import { ON_ITS_WAY_MS } from "./UnseenList";

// The card of what the product does (#568), with no talk: the fields, the one confirmation, and what is stored.

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  window.sessionStorage.clear();
  window.history.replaceState(null, "", window.location.pathname);
});

const show = (api: FakeApi, id: string) => {
  window.history.replaceState(null, "", `#validations/${id}`);
  return render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
};
const open = (id: string, change: (v: FakeApi["fake"]["world"]["validations"]["list"][number]) => void = () => {}) => {
  const api = createFakeApi("validations");
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  change(v);
  return { api, v, ...show(api, id) };
};
const press = async (name: string | RegExp) => {
  const found = await screen.findByRole("button", { name });
  await act(async () => void fireEvent.click(found));
};
/** Once the summary was in sight long enough to count as read. */
const accept = async (name = ACCEPT) => {
  await screen.findByRole("button", { name });
  await act(async () => new Promise((done) => setTimeout(done, ON_ITS_WAY_MS + 50)));
  await press(name);
};
/** On a page that has the list after the demo too. */
const changeIt = async () => {
  const found = await within(await screen.findByRole("region", { name: "What your product does" })).findByRole("button", { name: "Change something" });
  await act(async () => void fireEvent.click(found));
};
const button = (name: string | RegExp) => screen.getByRole<HTMLButtonElement>("button", { name });
const says = "What it does with Databricks, in your own words";
const describeIt = async (words: string) => fireEvent.change(await screen.findByLabelText(says), { target: { value: words } });
const pick = async (type: RegExp) => {
  const found = await screen.findByRole("radio", { name: type });
  await act(async () => void fireEvent.click(found));
};
const list = (name = JUST_CONFIRMING) => screen.findByRole("region", { name });
const lines = (el: HTMLElement) => within(el).getAllByRole("listitem").map((li) => li.textContent);
const tick = async (...words: string[]) => {
  for (const w of words) fireEvent.click(await screen.findByRole("checkbox", { name: w }));
};
const elsewhere = async (change: () => unknown) => act(async () => {
  await change();
  window.dispatchEvent(new Event("focus"));
});
const settle = (ms = 0) => act(async () => new Promise((done) => setTimeout(done, ms)));
const stage = () => document.querySelector(".fp-val-station-btn[aria-pressed=true] .fp-val-station-name")!.textContent;

/** The card of a connected product, filled in and on the summary. */
async function filledIn(id = "describe") {
  const all = open(id);
  await describeIt("It cleans rows.");
  await pick(/^Connected product/);
  await tick("Run SQL on Databricks", "Load data into Databricks");
  await press("Show the summary");
  await list();
  return all;
}

describe("a new validation", () => {
  it("has all 26 lines of its type on screen, shows back each one that was not ticked, and stores all with one press", async () => {
    const { api, v } = open("describe");
    const confirm = vi.spyOn(api.validations, "confirmInterview");
    await describeIt("It cleans rows.");
    expect(button("Show the summary").disabled).toBe(true);
    expect(screen.getByText("Choose how it works with Databricks first.")).toBeTruthy();
    await pick(/^Connected product/);
    // No Genie is no Genie One either, so the two are one line
    const boxes = await screen.findAllByRole("checkbox");
    const all = Object.keys(LIST_WORDS).filter((f) => f !== "embeds_sharing");
    expect(boxes.map((b) => b.closest("label")!.textContent!)).toHaveLength(25);
    await tick("Run SQL on Databricks", "Load data into Databricks", "Show answers from Genie, or use Genie One");
    expect(v).toMatchObject({ track: null, expectations: null, facts: {} }); // nothing counts yet
    await press("Show the summary");

    const no = await list();
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Acme Sync, by Acme", level: 4 }));
    // A yes to loading data is one to data
    const yes = lines(await list("What it does"));
    expect(yes).toEqual(["Show answers from Genie", "Read, write or manage data in Databricks", "Load data into Databricks", "Run SQL on Databricks"]);
    expect(lines(no).sort()).toEqual(all.map((f) => LIST_WORDS[f]).filter((w) => !yes.includes(w)).sort());
    expect(within(no).getAllByRole("group").map((g) => g.querySelector("h5")!.textContent)).toEqual(["People and AI", "Data", "How it connects", "Running and protecting"]);
    expect(within(no).queryByText(/more/)).toBeNull();
    // Exactly two ways on, and the first promises only what it does
    expect(within(document.querySelector<HTMLElement>(".fp-val-desk")!).getAllByRole("button").map((b) => b.textContent)).toEqual(["Accept and generate demo script", "Change something"]);

    await accept();
    expect(document.activeElement).toBe(await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ }));
    expect(stage()).toBe("Show");
    expect(v).toMatchObject({ track: "connected_isv", expectations: "It cleans rows." });
    expect(Object.keys(v.facts).sort()).toEqual([...all].sort());
    expect(v.facts.uses_genie_one).toMatchObject({ value: false, reason: "Confirmed in the list before the demo script, 2026-12-29" });
    expect(api.fake.requests.filter((r) => /^(PUT|POST)/.test(r))).toEqual([
      "PUT /api/validations/describe/interview", "PUT /api/validations/describe/interview", "POST /api/validations/describe/interview/confirm",
    ]);
    // Never a new check without saying so: a send in another tab at that moment has to refuse this press
    expect(confirm.mock.calls.map(([, body]) => body.new_check)).toEqual([false]);
    expect(Object.keys(window.sessionStorage)).toEqual([]);
  });

  it("says as the step what is on the card, here and in the chat, and names a type only once there is one", async () => {
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled; // jsdom has none
    onTestFinished(() => void delete (Element.prototype as Partial<Element>).scrollIntoView);
    await filledIn();
    const says = async (words: string) => {
      await screen.findByRole("heading", { level: 3, name: words });
      await within(screen.getByRole("region", { name: "Where Acme Sync stands" })).findByText(words);
    };
    await says("Read this once, then accept it.");
    expect(scrolled.mock.contexts.at(-1)).toBe(document.querySelector(".fp-val-desk")); // to that title, not under it
    expect(document.querySelector(".fp-val-sub")!.textContent).toBe("Acme");
    await press("Change something");
    await says("Change what is not right, then read it once more.");
    await press("Show the summary");
    await accept();
    await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ });
    expect(document.querySelector(".fp-val-sub")!.textContent).toBe("Acme, connected product");
  });

  it("changes one line on the summary, also to not sure, and says that this one stays open", async () => {
    const { v } = await filledIn();
    await press("Change something");
    const line = (name: string) => within(screen.getByRole("radiogroup", { name }));
    const answers = () => screen.getAllByRole("radiogroup").map((g) => within(g).getAllByRole<HTMLInputElement>("radio").findIndex((r) => r.checked));
    expect(answers().filter((a) => a === 2)).toEqual([]); // nothing is unsure by itself
    expect(line("Run SQL on Databricks").getByRole<HTMLInputElement>("radio", { name: "Does it" }).checked).toBe(true);
    fireEvent.click(line("Use Lakebase").getByRole("radio", { name: "Not sure" }));
    await press("Show the summary");
    expect(lines(await list("Not clear yet"))).toEqual(["Use Lakebase"]);
    expect(lines(await list())).not.toContain("Use Lakebase");
    await accept();
    await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ });
    expect(v.facts.uses_lakebase).toBeUndefined();
    expect(v.facts.uses_sql.value).toBe(true);
  });

  it.each([["built_on", /^Built on Databricks/, 2], ["delta_sharing", /^Data sharing/, 1], ["mcpm", /^MCP server/, 0]] as const)("asks %s only what its type has", async (track, name, count) => {
    const { v } = open("describe");
    await describeIt("It is a product.");
    await pick(name);
    await waitFor(() => expect(button("Show the summary").disabled).toBe(false));
    expect(screen.queryAllByRole("checkbox")).toHaveLength(count);
    await press("Show the summary");
    await accept();
    await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ });
    expect([v.track, Object.keys(v.facts).length]).toEqual([track, count]);
  });

  it("takes the type that the agent filled in, and shows it as picked", async () => {
    const api = createFakeApi("validations");
    window.history.replaceState(null, "", "#validations/new?product=Acme%20Tools&type=built_on");
    render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
    fireEvent.change(await screen.findByLabelText("Your company"), { target: { value: "Acme" } });
    expect(screen.queryByRole("radio")).toBeNull();
    await press("Start the validation");
    expect((await screen.findByRole<HTMLInputElement>("radio", { name: /^Built on Databricks/ })).checked).toBe(true);
    await screen.findByRole("checkbox", { name: "Act as an AI agent, or chat for its users" });
  });
});

describe("nothing typed gets lost", () => {
  it("in a reload before the summary, and after it", async () => {
    const { api, unmount } = open("describe");
    await describeIt("It cleans rows.");
    await pick(/^Connected product/);
    await tick("Use Lakebase");
    unmount();
    const again = show(api, "describe");
    expect((await screen.findByLabelText<HTMLTextAreaElement>(says)).value).toBe("It cleans rows.");
    expect((await screen.findByRole<HTMLInputElement>("checkbox", { name: "Use Lakebase" })).checked).toBe(true);
    await press("Show the summary");
    await list();
    again.unmount();
    show(api, "describe");
    expect(lines(await list("What it does"))).toEqual(["Use Lakebase"]);
  });

  it("when the list of the type or the save fails", async () => {
    const { api } = open("describe");
    await describeIt("It cleans rows.");
    const put = "PUT /api/validations/describe/interview";
    api.fake.world.failures[put] = { status: 503, body: { detail: { code: "database_unavailable", message: "Try again in a minute." } } };
    await pick(/^Connected product/);
    await screen.findByText("Try again in a minute.");
    expect(button("Show the summary").disabled).toBe(true);
    delete api.fake.world.failures[put];
    await press("Try again");
    await tick("Use Lakebase");
    api.fake.world.failures[put] = { status: 503, body: { detail: { code: "database_unavailable", message: "Try again in a minute." } } };
    button("Show the summary").focus();
    await press("Show the summary");
    await screen.findByText("Try again in a minute.");
    expect(document.activeElement).toBe(button("Show the summary"));
    delete api.fake.world.failures[put];
    await press("Show the summary");
    expect(lines(await list("What it does"))).toEqual(["Use Lakebase"]);
  });

  it("when another tab saved the card meanwhile: what was typed here goes on top, and the summary shows both", async () => {
    const { api } = open("describe");
    await describeIt("It cleans rows.");
    await pick(/^Connected product/);
    await tick("Use Lakebase");
    // Not heard of here: the save itself is refused first
    const stale = await api.validations.getInterview("describe");
    vi.spyOn(api.validations, "getInterview").mockResolvedValueOnce(stale);
    await act(async () => void (await api.validations.saveInterview("describe", { digest: stale.digest, product_name: "Acme Sync 2", choices: { is_bi: "yes" } })));
    await press("Show the summary");
    // Not as it was in the fields here: so it is marked, and what the partner chose is not
    expect(lines(await list("What it does"))).toEqual(["Show dashboards or reports (BI) New", "Use Lakebase"]);
    expect(screen.getByText("This summary changed while you were here. Look at it again.")).toBeTruthy();
    expect(screen.getByText(/^Acme Sync 2, by Acme/, { selector: "dd" }).textContent).toBe("Acme Sync 2, by Acme New");
    expect(screen.getByRole("heading", { level: 4, name: "Acme Sync 2, by Acme" })).toBeTruthy();
    expect(screen.getByText("It cleans rows.")).toBeTruthy();
  });

  it("when another tab accepted: the step goes on, and what was typed here stays, also after a detour", async () => {
    const { api } = open("describe");
    await describeIt("My other words.");
    await pick(/^Connected product/);
    await elsewhere(async () => {
      const { digest } = await api.validations.getInterview("describe");
      const saved = await api.validations.saveInterview("describe", { digest, description: "Theirs.", choices: { uses_sql: "yes" } });
      await api.validations.confirmInterview("describe", { digest: saved.digest, new_check: false });
    });
    await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ });
    // Its form is still there, on the stage that the partner was on, with what they typed
    expect(stage()).toBe("Describe");
    expect((await screen.findByLabelText<HTMLTextAreaElement>(says)).value).toBe("My other words.");
    await press(/^Show (done|in progress)/);
    await screen.findByText("You changed what your product does and did not accept it yet.");
    await press("Go to it");
    expect((await screen.findByLabelText<HTMLTextAreaElement>(says)).value).toBe("My other words.");
  });
});

describe("the press is for the card that was read", () => {
  const CHANGED = "This summary changed since you saw it, so nothing was saved. Look at it again.";
  const change = (api: FakeApi) => async () => {
    const { digest } = await api.validations.getInterview("describe");
    await api.validations.saveInterview("describe", { digest, choices: { is_bi: "yes" } });
  };

  const NOTE = "This summary changed while you were here. Look at it again.";

  it("stores nothing for a press on its way when the card changed, shows what is new from its heading on, and takes the next press", async () => {
    const { api, v } = await filledIn();
    await settle(ON_ITS_WAY_MS + 50);
    await elsewhere(change(api));
    await screen.findByText(NOTE);
    await press(ACCEPT);
    await screen.findByText(CHANGED);
    expect(v.facts).toEqual({});
    await settle();
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 4, name: "Acme Sync, by Acme" }));
    expect(lines(await list("What it does"))).toContain("Show dashboards or reports (BI) New");
    await accept();
    await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ });
    expect(v.facts.is_bi.value).toBe(true);
  });

  it("takes the first press for a changed card that was in sight, but none behind another window, nor a double click", async () => {
    const { api, v } = await filledIn();
    await press(ACCEPT); // the second click of "Show the summary"
    expect(v.facts).toEqual({});
    await settle(ON_ITS_WAY_MS + 50);
    const sight = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await elsewhere(change(api));
    await screen.findByText(NOTE);
    await accept();
    await screen.findByText(CHANGED);
    expect(v.facts).toEqual({});
    sight.mockRestore();
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    await settle(ON_ITS_WAY_MS + 50);
    await elsewhere(async () => {
      const { digest } = await api.validations.getInterview("describe");
      await api.validations.saveInterview("describe", { digest, choices: { uses_jdbc: "yes" } });
    });
    await accept(); // no refusal in between this time
    await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ });
    expect([v.facts.is_bi.value, v.facts.uses_jdbc.value]).toEqual([true, true]);
  });

  it("offers no Accept while a name has what stands for a token, and says what to change", async () => {
    const { v } = await filledIn();
    await press("Change something");
    const name = () => screen.getByLabelText("Your product");
    fireEvent.change(name(), { target: { value: `Acme ${"dapi" + "0a".repeat(16)}` } });
    await press("Show the summary");
    await screen.findByRole("heading", { level: 3, name: "Change the name first, then accept." });
    expect(screen.getByText("The product name had what looks like a password or a token. Take it out under “Change something”, then you can accept.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: ACCEPT })).toBeNull();
    await press("Change something");
    fireEvent.change(name(), { target: { value: `Acme ${TAKEN_OUT}` } });
    expect(button("Show the summary").disabled).toBe(true);
    expect(screen.getByText(`The product name had what looks like a password or a token. Take “${TAKEN_OUT}” out of it first.`)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Your company"), { target: { value: TAKEN_OUT } });
    expect(screen.getByText(`Both names had what looks like a password or a token. Take “${TAKEN_OUT}” out of them first.`)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Your company"), { target: { value: "Acme" } });
    fireEvent.change(name(), { target: { value: "Acme Two" } });
    await press("Show the summary");
    await accept();
    await screen.findByRole("heading", { level: 3, name: /^Upload a recording/ });
    expect(v.product).toBe("Acme Two");
  });

  it("gives a card that is new its own wait, also when the one before it was just about to count as read", async () => {
    const waits: (() => void)[] = [];
    const real = window.setTimeout.bind(window);
    const spy = vi.spyOn(window, "setTimeout").mockImplementation(((run: () => void, ms?: number, ...rest: unknown[]) => {
      if (ms === ON_ITS_WAY_MS) waits.push(run);
      return real(run, ms, ...rest);
    }) as typeof window.setTimeout);
    onTestFinished(() => spy.mockRestore());
    const { api, v } = await filledIn();
    expect(waits).toHaveLength(1);
    await elsewhere(change(api));
    await act(async () => waits[0]()); // it was on its way when the other card came
    await press(ACCEPT);
    await settle();
    expect(v.facts).toEqual({});
  });

  it("takes away what a double click selected on the card, and nothing that is selected elsewhere", async () => {
    await filledIn();
    const selection = window.getSelection()!;
    selection.selectAllChildren(document.querySelector(".fp-val-card li")!);
    await settle(ON_ITS_WAY_MS + 50);
    expect(selection.rangeCount).toBe(0);
    await press("Change something");
    await press("Show the summary");
    await list();
    selection.selectAllChildren(document.querySelector(".fp-val-name-big")!);
    await settle(ON_ITS_WAY_MS + 50);
    expect(selection.toString()).toBe("Acme Sync");
  });

  it.each(["describe", "prove"])("leaves somebody who types in the chat there, after a save, a refusal and the press: %s", async (id) => {
    const { api, v } = id === "describe" ? await filledIn() : open(id);
    if (id === "prove") await press(/^Describe/);
    await (id === "describe" ? press("Change something") : changeIt());
    fireEvent.click(within(await screen.findByRole("radiogroup", { name: "Use Lakebase" })).getByRole("radio", { name: "Does it" }));
    const chat = document.body.appendChild(document.createElement("textarea"));
    onTestFinished(() => chat.remove());
    const during = async (name: string) => {
      const found = await screen.findByRole("button", { name });
      await act(async () => {
        fireEvent.click(found);
        chat.focus(); // while it is saved
      });
      await settle(ON_ITS_WAY_MS + 50);
      expect(document.activeElement).toBe(chat);
    };
    await during("Show the summary");
    await list();
    v.card = { ...v.card!, answers: { ...v.card!.answers, is_bi: "yes" } }; // and nobody told the page
    await during(ACCEPT);
    await screen.findByText(CHANGED);
    await during(ACCEPT);
    await waitFor(() => expect(v.facts.uses_lakebase?.value).toBe(true));
    expect(api.fake.requests.filter((r) => r.endsWith("/confirm"))).toHaveLength(2);
  });

  it("promises a script only for a press that makes one", async () => {
    await filledIn();
    await accept();
    await press(/^Describe/);
    await changeIt();
    await describeIt("It cleans rows and columns.");
    await press("Show the summary");
    await screen.findByRole("button", { name: ACCEPT_TEXTS });
    expect(screen.queryByRole("button", { name: ACCEPT })).toBeNull();
    await changeIt();
    fireEvent.click(within(await screen.findByRole("radiogroup", { name: "Use Lakebase" })).getByRole("radio", { name: "Does it" }));
    await press("Show the summary");
    await screen.findByRole("button", { name: ACCEPT });
  });

  it("reads the card again after a refusal, though this page heard of no change", async () => {
    const { api, v } = await filledIn();
    await settle(ON_ITS_WAY_MS + 50);
    v.card = { ...v.card!, answers: { ...v.card!.answers, is_bi: "yes" } }; // and nobody told the page
    await press(ACCEPT);
    await screen.findByText(CHANGED);
    expect(lines(await list("What it does"))).toContain("Show dashboards or reports (BI) New");
    expect(api.fake.requests.at(-1)).toBe("GET /api/validations/describe/interview");
  });

  it("puts the focus back on the button when the press failed, and says why beside it", async () => {
    const { api, v } = await filledIn();
    await settle(ON_ITS_WAY_MS + 50);
    button(ACCEPT).focus();
    vi.spyOn(api.validations, "confirmInterview").mockImplementationOnce(async () => {
      (document.activeElement as HTMLElement).blur(); // a browser does this to a button that is off, jsdom does not
      throw new ApiError(503, "Try again in a minute.");
    });
    await press(ACCEPT);
    const why = await screen.findByText("Try again in a minute.");
    await settle();
    expect(document.activeElement).toBe(button(ACCEPT));
    expect(why.compareDocumentPosition(button(ACCEPT)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(why.previousElementSibling).toBe(screen.getByRole("region", { name: JUST_CONFIRMING }));
    await press(ACCEPT);
    await waitFor(() => expect(v.track).toBe("connected_isv"));
  });

  it("counts from when the card came in sight, also when it is read again meanwhile with nothing new", async () => {
    const { v } = await filledIn();
    await settle(ON_ITS_WAY_MS * 0.6);
    await elsewhere(() => {});
    await settle(ON_ITS_WAY_MS * 0.6);
    await press(ACCEPT);
    await waitFor(() => expect(v.track).toBe("connected_isv"));
  });

  it("goes on after a press whose reply was lost", async () => {
    const { api, v } = open("prove", (v) => void (v.facts = {}));
    await press(/^Describe/);
    await list();
    const confirm = api.validations.confirmInterview;
    vi.spyOn(api.validations, "confirmInterview").mockImplementationOnce(async (...a) => {
      await confirm(...a);
      throw new ApiError(504, "Gateway timeout");
    });
    await accept();
    await waitFor(() => expect(stage()).toBe("Review"));
    expect(v.facts.is_bi.value).toBe(false);
  });
});

describe("a validation that has answers", () => {
  it("shows what is stored with its reasons, asks for no press, and keeps all of it when one line changes", async () => {
    const { v } = open("prove", (v) => {
      for (const f of Object.keys(LIST_WORDS)) v.facts[f] = { value: f === "uses_sql", reason: f === "uses_sql" ? null : "We only read.", at: "2026-12-27T15:00:00Z" };
    });
    await press(/^Describe/);
    const no = await list("What it does not do");
    expect(within(no).getAllByText("You said: We only read.").length).toBe(lines(no).length);
    expect(screen.queryByRole("button", { name: ACCEPT })).toBeNull();
    await changeIt();
    expect((await screen.findByLabelText<HTMLTextAreaElement>(says)).value).toBe(v.expectations);
    fireEvent.click(within(screen.getByRole("radiogroup", { name: /^Use Lakebase/ })).getByRole("radio", { name: "Does it" }));
    await press("Show the summary");
    await list();
    expect(v.facts.uses_lakebase.value).toBe(false);
    await accept();
    await waitFor(() => expect(stage()).toBe("Review"));
    expect(v.facts.uses_lakebase.value).toBe(true);
    expect(v.facts.is_bi.reason).toBe("We only read.");

    // Accepted once: from here on they read only what they change
    await press(/^Describe/);
    await changeIt();
    fireEvent.click(within(await screen.findByRole("radiogroup", { name: /^Load data into/ })).getByRole("radio", { name: "Does it" }));
    await press("Show the summary");
    await screen.findByText("This is what you changed. All the rest stays as you accepted it.");
    expect(lines(await list("What it does"))).toEqual(["Read, write or manage data in Databricks", "Load data into Databricks"]);
    expect(screen.queryByRole("region", { name: JUST_CONFIRMING })).toBeNull();
    expect(button(ACCEPT).className).not.toContain("fp-next-action"); // the step above has the one Lava fill
  });

  it("says that a change is not accepted yet, in every stage and after a reload, until it is", async () => {
    const { api, unmount } = open("prove");
    const NOT_YET = "You changed what your product does and did not accept it yet.";
    await press(/^Describe/);
    await changeIt();
    fireEvent.click(within(await screen.findByRole("radiogroup", { name: "Use Lakebase" })).getByRole("radio", { name: "Does it" }));
    await press("Show the summary");
    await screen.findByRole("button", { name: ACCEPT });
    expect(screen.queryByText(/^You approved a package/)).toBeNull(); // there is none here
    await press(/^Show (done|in progress)/);
    await screen.findByText(NOT_YET);
    unmount();
    show(api, "prove");
    await screen.findByText(NOT_YET);
    await press("Go to it");
    await accept();
    await waitFor(() => expect(screen.queryByText(NOT_YET)).toBeNull());
    expect(Object.keys(window.sessionStorage)).toEqual([]);
  });

  it("says before the press that it ends an approval, or can end it for a new User-Agent alone", async () => {
    const { v } = open("approved");
    const ENDS = "You approved a package that is not sent yet. If you accept this, that approval ends and the package needs a new one.";
    await press(/^Describe/);
    await changeIt();
    fireEvent.change(screen.getByLabelText(/^The User-Agent/), { target: { value: "Acme_Other/2" } });
    await press("Show the summary");
    // The User-Agent is not in the package, but what the logs show for it can be
    await screen.findByText(/^You approved a package that is not sent yet\. If you accept this, that approval can end, because what your logs show counts only for the User-Agent that was searched for\./);
    expect(screen.queryByText(ENDS)).toBeNull();
    await changeIt();
    fireEvent.change(await screen.findByLabelText("Your product"), { target: { value: "Acme Alarms" } });
    await press("Show the summary");
    await screen.findByText(ENDS);
    await accept(ACCEPT_TEXTS);
    await screen.findByRole("heading", { level: 3, name: /then approve it/ });
    expect(v.product).toBe("Acme Alarms");
  });

  it("goes back to what it was with Cancel, also from another type", async () => {
    const { v, api } = open("prove");
    await press(/^Describe/);
    await changeIt();
    await describeIt("Something else.");
    await pick(/^MCP server/);
    await screen.findByText(/^Another type has another checklist/);
    await press("Cancel");
    expect(await within(screen.getByRole("region", { name: "What your product does" })).findByText(v.expectations!)).toBeTruthy();
    expect((await api.validations.getInterview("prove")).track).toBe("connected_isv");
    await waitFor(() => expect(Object.keys(window.sessionStorage)).toEqual([]));
  });

  it("says when the video seems to show what the partner says it does not do, and takes the press all the same", async () => {
    const { v } = open("prove", (v) => {
      v.facts = {};
      v.points[0] = { ...v.points[0], title: "Asks Genie a question", start_s: 134 };
    });
    await press(/^Describe/);
    const line = within(await list()).getByText(/^Show answers from Genie/).closest("li")!;
    expect(line.textContent).toBe("Show answers from Genie, or use Genie OneYour video seems to show this at 2:14.");
    await accept();
    await waitFor(() => expect(v.facts.uses_genie?.value).toBe(false));
  });

  it("confirms the type of one that was described before, from the suggestion of its demo", async () => {
    const { v } = open("type");
    expect((await screen.findByRole<HTMLInputElement>("radio", { name: /^Connected product/ })).checked).toBe(true);
    expect((await screen.findByLabelText<HTMLTextAreaElement>(says)).value).toBe(v.expectations);
    await tick("Run SQL on Databricks");
    expect(screen.getByText("From your demo, this looks like: Connected product.")).toBeTruthy(); // stays, though the type is on the card by now
    await press("Show the summary");
    await accept();
    await screen.findByRole("heading", { level: 3, name: /^Read exactly/ });
    expect(v.track).toBe("connected_isv");
  });

  it("after a send, shows what was stored, and a changed answer starts a new check", async () => {
    const { v } = open("sent", (v) => void delete v.facts.is_bi);
    await press(/^Describe/);
    await list("What it does not do");
    expect(screen.queryByText("Show dashboards or reports (BI)")).toBeNull(); // nobody said so
    await changeIt();
    fireEvent.click(within(await screen.findByRole("radiogroup", { name: /^Use Lakebase/ })).getByRole("radio", { name: "Does it" }));
    await press("Show the summary");
    await settle(ON_ITS_WAY_MS + 50);
    await press("Start a new check with this answer");
    await waitFor(() => expect([v.cycle, v.sentAt, v.facts.uses_lakebase.value]).toEqual([2, null, true]));
  });
});
