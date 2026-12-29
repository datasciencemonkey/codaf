import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { noEvidence, validationView } from "../api/fake/validations.fake";
import { ApiError } from "../api/views";
import { FloorShell } from "../floor/FloorShell";
import { changedBesides } from "./PackageContents";
import { ON_ITS_WAY_MS } from "./UnseenList";

// One yes to what the demo did not show, at the top of the review (#567).

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

const NAME = "We did not see these in your demo. Does your app do them?";
const list = () => screen.findByRole("region", { name: NAME });
const lines = (el: HTMLElement) => within(el).getAllByRole("listitem").map((li) => li.textContent);
const button = (name: string | RegExp) => screen.getByRole<HTMLButtonElement>("button", { name });
const press = async (name: string | RegExp) => act(async () => fireEvent.click(await screen.findByRole("button", { name })));

const NOTHING = "This list changed since you saw it, so nothing was saved. Look at the list again.";
/** Told that nothing was saved, and time to see the new list. */
const told = async (words = NOTHING) => {
  await screen.findByText(words);
  await pass(ON_ITS_WAY_MS + 50);
};
const pass = (ms: number) => act(async () => new Promise((done) => setTimeout(done, ms)));
const HERE = "This list changed while you were here. Look at it again.";
/** Something that puts "People sign in with OAuth" on the list. */
const oneMore = (v: { evidence: Record<string, unknown>; facts: Record<string, unknown> }) => {
  delete v.evidence["connected.oauth.u2m"];
  v.facts.has_users = { value: true, reason: null, at: "2026-12-27T15:00:00Z" };
};

/** The review page, where the first `open` items of the checklist were not seen, or this one validation. */
async function review(open: number, id = "review") {
  const api = createFakeApi("validations");
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  const ids = validationView(v).items.filter((i) => i.status === "verified").slice(-open).map((i) => i.item_id);
  for (const i of ids) v.evidence[i] = [];
  window.history.replaceState(null, "", `#validations/${id}`);
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  await screen.findByRole("button", { name: "Approve this package" });
  return { api, v, now: () => validationView(v), ids };
}
const elsewhere = async (change: () => void) => {
  change();
  await act(async () => void window.dispatchEvent(new Event("focus")));
};

it("shows every line under its heading, above the package, and one yes puts the new package on screen to approve", async () => {
  const { api, now } = await review(6);
  const claimAll = vi.spyOn(api.validations, "claimAll");
  const box = await list();
  const now0 = now();
  const { unseen, score } = now0;
  expect(unseen!.length).toBeGreaterThan(5);
  expect(lines(box)).toEqual(unseen!.map((l) => l.words));
  for (const group of new Set(unseen!.map((l) => l.group!))) {
    expect(lines(within(box).getByRole("group", { name: group }))).toEqual(unseen!.filter((l) => l.group === group).map((l) => l.words));
  }
  expect(within(box).queryAllByRole("checkbox")).toEqual([]);
  expect(box.compareDocumentPosition(screen.getByRole("region", { name: "What Databricks reads first" }))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(button("Approve this package").disabled).toBe(false);

  await press("Yes, it does all of these");
  expect(claimAll.mock.calls).toEqual([["review", { listed: unseen!.map((l) => l.item_id), left_out: [], digest: now0.unseen_digest }]]);
  await screen.findByText("Saved, and in the package below. Your word counts for half and is marked as your word.");
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
  expect(document.activeElement).toBe(screen.getByRole("group", { name: "What we did not see in your demo" }));
  expect(now().score).toBeGreaterThan(score);
  expect(document.activeElement!.textContent).toContain(`Score ${now().score} of 100${now().score_shown} shown ${now().score_by_word} by your word`);
  // No press in between: what is on screen is what is approved
  expect(screen.queryByText(/^Something changed since/)).toBeNull();
  expect(document.querySelector(".fp-val-changed")).toBeNull();
  await press("Approve this package");
  await screen.findByRole("button", { name: "Hold to send" });
});

it("does not let the older package be approved while the new one is read", async () => {
  const { api } = await review(2);
  const { getPackage } = api.validations;
  let go = () => {};
  const held = new Promise<void>((done) => (go = done));
  vi.spyOn(api.validations, "getPackage").mockImplementation((id) => held.then(() => getPackage(id)));
  await press("Yes, it does all of these");
  await screen.findByText(/^Saved\. Your word/);
  expect(button("Adding your answers").disabled).toBe(true);
  await act(async () => go());
  await waitFor(() => expect(button("Approve this package").disabled).toBe(false));
});

it("announces the new package when somebody else changed it too, and marks what", async () => {
  const { api, v } = await review(2);
  const { claimAll } = api.validations;
  vi.spyOn(api.validations, "claimAll").mockImplementation((id, body) => {
    v.expectations = "Something else.";
    return claimAll(id, body);
  });
  await press("Yes, it does all of these");
  await screen.findByText(/^Something changed since you opened this/);
  expect(screen.queryByRole("button", { name: "Approve this package" })).toBeNull();
  await press("Show what changed");
  expect(document.querySelector("[data-part=description] .fp-val-changed")).not.toBeNull();
  expect(button("Approve this package").disabled).toBe(false);
});

it("takes lines out with ticked boxes, keeps them as one quiet line, and lets the partner change it", async () => {
  const { api, v, now } = await review(3);
  const claimAll = vi.spyOn(api.validations, "claimAll");
  const [first, second, third] = now().unseen!;
  await press("Change something");
  const boxes = within(await list()).getAllByRole<HTMLInputElement>("checkbox");
  expect(boxes.map((b) => b.checked)).toEqual([true, true, true]);
  await waitFor(() => expect(document.activeElement).toBe(boxes[0]));
  fireEvent.click(screen.getByRole("checkbox", { name: first.words }));
  screen.getByText("Your changes in the list at the top are not saved yet.");
  await press("Yes, it does these 2");
  expect(claimAll).toHaveBeenLastCalledWith("review", { listed: [second.item_id, third.item_id], left_out: [first.item_id], digest: expect.any(String) });
  await screen.findByText("You left 1 open.");
  expect(v.evidence[first.item_id]).toEqual([]);
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();

  // It changed its mind, and takes that back with the keyboard still in place
  await press("Change this");
  expect((await screen.findByRole<HTMLInputElement>("checkbox", { name: first.words })).checked).toBe(false);
  await press("Cancel");
  await waitFor(() => expect(document.activeElement).toBe(button("Change this")));
  await press("Change this");
  fireEvent.click(await screen.findByRole("checkbox", { name: first.words }));
  await press("Yes, it does this");
  await waitFor(() => expect(screen.queryByText("You left 1 open.")).toBeNull());
  expect(now().unseen).toEqual([]);
});

it("asks nobody again about what was left out, until the server does, and then sends the whole list", async () => {
  const { api, v, now } = await review(2);
  const [first, second] = now().unseen!;
  await press("Change something");
  for (const l of [first, second]) fireEvent.click(screen.getByRole("checkbox", { name: l.words }));
  await press("Leave all of this open");
  await screen.findByText("You left 2 open.");
  expect(screen.queryByText(/^Saved/)).toBeNull(); // nothing counts, so nothing is said about it
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
  // The server asks again about one of them
  await elsewhere(() => void (v.leftOut = { [first.item_id]: v.leftOut![first.item_id] }));
  const box = await screen.findByRole("region", { name: "We did not see this in your demo. Does your app do it?" });
  expect(lines(box)).toEqual([second.words]);
  await told(HERE);
  const claimAll = vi.spyOn(api.validations, "claimAll");
  await press("Yes, it does this");
  expect(claimAll).toHaveBeenCalledWith("review", { listed: [second.item_id], left_out: [first.item_id], digest: expect.any(String) });
  await screen.findByText("You left 1 open.");
});

it("shows the new list when it changed, says that nothing was saved, and keeps what was taken out", async () => {
  const { api, v, now, ids } = await review(3);
  const { claimAll } = api.validations;
  const spy = vi.spyOn(api.validations, "claimAll").mockImplementationOnce((id, body) => {
    oneMore(v);
    return claimAll(id, body);
  });
  const [first] = now().unseen!;
  await press("Change something");
  fireEvent.click(screen.getByRole("checkbox", { name: first.words }));
  await press("Yes, it does these 2");
  await told();
  // Named as new, and in words
  expect(await screen.findByRole("checkbox", { name: "People sign in with OAuth New" })).toHaveProperty("checked", true);
  expect(within(await list()).getAllByText("New")).toHaveLength(1);
  expect(screen.getByRole("checkbox", { name: first.words })).toHaveProperty("checked", false);
  expect(ids.every((i) => v.evidence[i].length === 0)).toBe(true);
  await press("Yes, it does these 3");
  await screen.findByText("You left 1 open.");
  expect(spy).toHaveBeenCalledTimes(2);
  expect(screen.queryByText(/nothing was saved/)).toBeNull();
});

it("sends the digest of the lines on screen, and says so when a line reads differently by then", async () => {
  const { api, now } = await review(2);
  const { get, claimAll } = api.validations;
  const old = now();
  // An update of the app gave a line other words, and the page has not read it yet
  const updated = { ...old, unseen: old.unseen!.map((l, i) => (i === 0 ? { ...l, words: "Other words" } : l)), unseen_digest: "other" };
  const spy = vi.spyOn(api.validations, "claimAll").mockImplementation((id, body) => (body.digest === "other" ? claimAll(id, { ...body, digest: old.unseen_digest! }) : Promise.reject(new ApiError(409, "This list changed since you saw it.", "draft_changed"))));
  const reads = vi.spyOn(api.validations, "get").mockImplementation(async () => updated);
  await press("Yes, it does all of these");
  expect(spy.mock.lastCall![1].digest).toBe(old.unseen_digest);
  await told("This list changed since you saw it.");
  await waitFor(() => expect(lines(screen.getByRole("region", { name: NAME }))[0]).toBe("Other words New"));
  reads.mockImplementation(get);
  await press("Yes, it does all of these");
  expect(spy.mock.lastCall![1].digest).toBe("other");
  await screen.findByText(/^Saved/);
});

it.each(["the list", "boxes"])("takes no yes for a line that came while they read, before they were told and pressed again: %s", async (how) => {
  const { api, v, now, ids } = await review(3);
  const claimAll = vi.spyOn(api.validations, "claimAll");
  const read = now();
  const [first, ...rest] = read.unseen!.map((l) => l.item_id);
  const boxes = how === "boxes";
  if (boxes) {
    await press("Change something");
    fireEvent.click(screen.getByRole("checkbox", { name: read.unseen![0].words }));
  }
  const box = await list();
  // The press is on its way when the lines are swapped: it lands before anybody can read the new one
  const swapped = new MutationObserver(() => {
    swapped.disconnect();
    fireEvent.click(within(box).getByRole("button", { name: /^Yes, it does/ }));
  });
  swapped.observe(box, { childList: true, subtree: true });
  await elsewhere(() => oneMore(v));
  await told();
  expect(claimAll.mock.calls).toEqual([["review", { listed: boxes ? rest : [first, ...rest], left_out: boxes ? [first] : [], digest: read.unseen_digest }]]);
  expect(ids.every((i) => v.evidence[i].length === 0)).toBe(true);
  expect(v.evidence["connected.oauth.u2m"]).toBeUndefined();
  if (boxes) expect(screen.getByRole("checkbox", { name: read.unseen![0].words })).toHaveProperty("checked", false);
  // Told, and pressed again
  await press(/^Yes, it does/);
  await screen.findByText(/^Saved/);
  expect(claimAll).toHaveBeenCalledTimes(2);
  expect(v.evidence["connected.oauth.u2m"]).toHaveLength(1);
});

it("takes the first press once the note and the new lines were on screen for a moment", async () => {
  const { api, v } = await review(2);
  const claimAll = vi.spyOn(api.validations, "claimAll");
  const box = await list();
  expect(screen.queryByText(HERE)).toBeNull();
  await elsewhere(() => oneMore(v));
  await told(HERE);
  // Both stay until the answer
  expect(screen.getByText(HERE)).toBeTruthy();
  expect(within(box).getAllByText("New")).toHaveLength(1);
  await press("Yes, it does all of these");
  await screen.findByText(/^Saved/);
  expect(claimAll).toHaveBeenCalledTimes(1);
  expect(v.evidence["connected.oauth.u2m"]).toHaveLength(1);
  expect(screen.queryByText(/^This list changed/)).toBeNull();
});

it("needs no second press when the list only got shorter", async () => {
  const { api, v, ids } = await review(3);
  await list();
  await elsewhere(() => void (v.evidence[ids[0]] = [noEvidence({ source: "partner", words: "It does." })]));
  await told(HERE);
  expect(screen.queryByText("New")).toBeNull();
  const claimAll = vi.spyOn(api.validations, "claimAll");
  await press("Yes, it does all of these");
  await screen.findByText(/^Saved/);
  expect(claimAll).toHaveBeenCalledTimes(1);
});

/** The page reads a list with these other words for its lines. No server is asked. */
async function reading() {
  const { api, now } = await review(2);
  const old = now();
  const claimAll = vi.spyOn(api.validations, "claimAll").mockRejectedValue(new ApiError(409, NOTHING, "draft_changed"));
  const get = vi.spyOn(api.validations, "get");
  const is = (words: string) => ({ ...old, unseen: old.unseen!.map((l, i) => (i ? l : { ...l, words })), unseen_digest: words });
  await list();
  return { claimAll, get, old, reads: (words: string) => elsewhere(() => void get.mockResolvedValue(is(words))), sent: () => claimAll.mock.lastCall![1].digest };
}

it("counts from the last change, and what is new since they began to read stays named", async () => {
  const { old, reads, sent } = await reading();
  await reads("B");
  await pass(ON_ITS_WAY_MS * 0.6);
  await reads("C");
  await pass(ON_ITS_WAY_MS * 0.6);
  await press("Yes, it does all of these");
  expect(sent()).toBe(old.unseen_digest);
  await pass(ON_ITS_WAY_MS + 50);
  await press("Yes, it does all of these");
  expect(sent()).toBe("C");
  await reads("D");
  await pass(ON_ITS_WAY_MS + 50);
  expect(lines(await list())).toEqual(["D New", old.unseen![1].words]);
});

it("counts only while the page can be seen", async () => {
  const { old, reads, sent } = await reading();
  const can = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  await reads("B");
  await pass(ON_ITS_WAY_MS + 50);
  await press("Yes, it does all of these");
  expect(sent()).toBe(old.unseen_digest);
  can.mockReturnValue("visible");
  await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
  await press("Yes, it does all of these");
  expect(sent()).toBe(old.unseen_digest);
  await pass(ON_ITS_WAY_MS + 50);
  await press("Yes, it does all of these");
  expect(sent()).toBe("B");
  can.mockRestore();
});

it("does not count the list on screen as read when the new one could not be read after a refusal", async () => {
  const { claimAll, get, old } = await reading();
  get.mockRejectedValue(new ApiError(0, "Couldn't reach PartyFact. Try again.", "network"));
  for (const n of [1, 2]) {
    await press("Yes, it does all of these");
    await told();
    expect(claimAll.mock.calls.map(([, body]) => body.digest)).toEqual(Array(n).fill(old.unseen_digest));
  }
  expect(screen.queryByText("New")).toBeNull();
});

it("takes no yes for a new line that came with the reply to the one before", async () => {
  const { api, v } = await review(2);
  const { claimAll } = api.validations;
  const spy = vi.spyOn(api.validations, "claimAll").mockImplementationOnce(async (id, body) => {
    await claimAll(id, body);
    oneMore(v);
    return validationView(v);
  });
  await press("Yes, it does all of these");
  await press("Yes, it does this");
  expect(spy).toHaveBeenCalledTimes(2);
  expect(v.evidence["connected.oauth.u2m"]).toBeUndefined();
  await told();
  expect(screen.getAllByText("New")).toHaveLength(1);
  await press("Yes, it does this");
  await screen.findByText(/^Saved/);
  expect(v.evidence["connected.oauth.u2m"]).toHaveLength(1);
});

it("puts the focus back on the button after a refusal, unless it is somewhere else by then", async () => {
  const { claimAll } = await reading();
  let refuse = () => {};
  claimAll.mockImplementation(() => new Promise((_, no) => (refuse = () => no(new ApiError(409, NOTHING, "draft_changed")))));
  const yes = button("Yes, it does all of these");
  for (const other of [null, button("See the full checklist")]) {
    yes.focus();
    await press("Yes, it does all of these");
    yes.blur(); // as Chrome does with a button that gets disabled
    other?.focus();
    await act(async () => refuse());
    await screen.findByText(NOTHING);
    expect(document.activeElement).toBe(other ?? yes);
  }
  // A key that is held down presses nothing again
  expect(fireEvent.keyDown(yes, { key: "Enter", repeat: true })).toBe(false);
  expect(fireEvent.keyDown(yes, { key: "Enter" })).toBe(true);
});

it("says what the server refused, and not that it may have been saved", async () => {
  const { api, now } = await review(2);
  vi.spyOn(api.validations, "claimAll").mockRejectedValue(new ApiError(409, "This check was sent already.", "already_sent"));
  vi.spyOn(api.validations, "get").mockResolvedValue({ ...now(), unseen: [], unseen_digest: "none" });
  await press("Yes, it does all of these");
  await waitFor(() => expect(screen.queryByRole("region", { name: NAME })).toBeNull());
  expect(screen.getByText("This check was sent already.")).toBeTruthy();
  expect(screen.queryByText(/may have been saved/)).toBeNull();
});

it("refuses a press that was on its way when the refusal put the new list on screen", async () => {
  const { api, v } = await review(2);
  const { claimAll } = api.validations;
  const spy = vi.spyOn(api.validations, "claimAll").mockImplementationOnce((id, body) => {
    oneMore(v);
    return claimAll(id, body);
  });
  await press("Yes, it does all of these");
  await screen.findByText(NOTHING);
  await press("Yes, it does all of these");
  await told();
  expect(spy.mock.calls.map(([, body]) => body.listed.length)).toEqual([2, 2]);
  expect(v.evidence["connected.oauth.u2m"]).toBeUndefined();
  await press("Yes, it does all of these");
  await screen.findByText(/^Saved/);
});

it("does not take a list that went away and came back as another one for the one they read", async () => {
  const { api, v } = await review(2);
  await list();
  const get = vi.spyOn(api.validations, "get").mockImplementation(async () => ({ ...validationView(v), unseen: [], unseen_digest: "none" }));
  await elsewhere(() => {});
  await waitFor(() => expect(screen.queryByRole("region", { name: NAME })).toBeNull());
  get.mockRestore();
  await elsewhere(() => oneMore(v));
  await screen.findByText(HERE);
});

it("says that nothing was saved when the list is gone altogether", async () => {
  const { api, v, now } = await review(2);
  const { claimAll } = api.validations;
  vi.spyOn(api.validations, "claimAll").mockImplementation(async (id, body) => {
    await claimAll(id, { listed: now().unseen!.map((l) => l.item_id), left_out: [], digest: now().unseen_digest! }); // another tab was first
    return claimAll(id, body);
  });
  await press("Yes, it does all of these");
  await waitFor(() => expect(screen.queryByRole("region", { name: NAME })).toBeNull());
  expect(screen.getByText("This list changed before your answer got here, so nothing was saved.")).toBeTruthy();
  expect(v.leftOut).toBeUndefined();
});

it("lets the package be approved after a yes that did not get through", async () => {
  const { api } = await review(2);
  vi.spyOn(api.validations, "claimAll").mockRejectedValue(new ApiError(0, "Couldn't reach PartyFact. Try again.", "network"));
  await press("Yes, it does all of these");
  await screen.findByText("Couldn't reach PartyFact. Try again.");
  await list();
  expect(button("Approve this package").disabled).toBe(false);
});

it.each([0, 1])("says that an answer may have been saved when only the reply was lost, with %i taken out", async (out) => {
  const { api, now } = await review(2);
  const { claimAll } = api.validations;
  vi.spyOn(api.validations, "claimAll").mockImplementation(async (id, body) => {
    await claimAll(id, body);
    throw new ApiError(0, "Couldn't reach PartyFact. Try again.", "network");
  });
  if (out) {
    await press("Change something");
    fireEvent.click(screen.getByRole("checkbox", { name: now().unseen![0].words }));
  }
  await press(/^Yes, it does/);
  expect((await screen.findByText("Your answer may have been saved. Look at the package below.")).getAttribute("role")).toBe("alert");
  expect(screen.queryByText(/^Couldn't reach/)).toBeNull();
  expect(screen.queryAllByRole("checkbox")).toEqual([]);
  expect(document.activeElement).toBe(screen.getByRole("group", { name: "What we did not see in your demo" }));
  if (out) await screen.findByText("You left 1 open.");
  await screen.findByRole("button", { name: "Show what changed" });
});

it("says why there is no list when a file could not be compared, in the package itself", async () => {
  const { v } = await review(2);
  await list();
  const why = "The reader looked at it and gave no usable answer.";
  expect(screen.queryByText(why)).toBeNull();
  await elsewhere(() => {
    v.notCompared = [{ source: "demo", file_id: "demo1", why, item_ids: ["connected.demo"] }];
    v.checkNote = "Nothing changed since the last check.";
    v.evidence = Object.fromEntries(Object.entries(v.evidence).map(([id, all]) => [id, all.filter((e) => e.source !== "demo")]));
  });
  await waitFor(() => expect(screen.queryByRole("region", { name: NAME })).toBeNull());
  await press("Show what changed");
  const summary = screen.getByRole("region", { name: "What Databricks reads first" });
  expect(within(summary).getByText("Not compared by the app").closest("dl > div")!.textContent).toContain(why);
});

it("puts no package on screen by itself while a change from the checklist waits there, and says so until it is shown", async () => {
  const { now } = await review(2, "prove");
  await press("See the full checklist");
  const answers = within(screen.getByRole("region", { name: /^(Make your list shorter|Your answers)$/ }));
  fireEvent.click(answers.getAllByRole("radio", { name: "Yes" })[0]);
  fireEvent.click(answers.getAllByRole("button", { name: "Save answers" })[0]);
  await screen.findByText(/^Your package above changed\./);
  const by = now().score_by_word ?? 0;
  await told(HERE); // their answer changed the list too
  await press("Yes, it does all of these");
  await waitFor(() => expect(now().score_by_word ?? 0).toBeGreaterThan(by));
  await screen.findByRole("group", { name: "What we did not see in your demo" });
  expect(screen.getByText(/^Your package above changed\./)).toBeTruthy();
  await press("Show what changed");
  expect(screen.queryByText(/^Your package above changed\./)).toBeNull();
  expect(screen.queryByRole("button", { name: "Show what changed" })).toBeNull();
});

it("is gone once the package is approved, though nobody answered", async () => {
  await review(2);
  await list();
  await press("Approve this package");
  await screen.findByRole("button", { name: "Hold to send" });
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
});

it("takes only the partner's word on these very items for their own change", async () => {
  const api = createFakeApi("validations");
  const { manifest: before } = await api.validations.getPackage("review");
  const [a, b] = before.items;
  const yes = new Set([a.item_id]);
  const said = (from: typeof a.status, to: typeof a.status, item = a, more: Partial<typeof a> = {}) => {
    const set = (change: Partial<typeof a>) => ({ ...before, items: before.items.map((i) => (i === item ? { ...i, ...change } : i)) });
    return changedBesides(set({ status: from, claim: null }), { ...set({ status: to, claim: "Yes.", ...more }), score: 1 }, yes);
  };
  for (const from of ["open", "unclear"] as const) expect(said(from, "claimed")).toEqual([]);
  for (const from of ["shown", "partly"] as const) expect(said(from, from)).toEqual([]);
  // What a yes cannot do, so somebody or something else did
  for (const [from, to] of [["open", "failed"], ["open", "not_applicable"], ["partly", "claimed"], ["partly", "verified"], ["shown", "conflict"]] as const) expect(said(from, to)).toEqual(["items"]);
  expect(said("open", "claimed", a, { evidence: b.evidence.length ? [] : b.evidence, title: "Other" })).toEqual(["items"]);
  expect(said("open", "claimed", b)).toEqual(["items", "told"]);
});
