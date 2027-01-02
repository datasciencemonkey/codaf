import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { groupMarks, type RulerMark } from "./DemoPlayer";

// What the app saw in the demo is listed straight away, and nothing has to be done with it (#567).

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  window.history.replaceState(null, "", window.location.pathname);
  window.sessionStorage.clear();
});

type Stored = ReturnType<typeof createFakeApi>["fake"]["world"]["validations"]["list"][number];
async function open(id = "fortyPoints", scenario: "validations" | "validationWaits" = "validationWaits", change?: (v: Stored) => void) {
  const api = createFakeApi(scenario);
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  change?.(v);
  const sent: { state: string; point_ids: string[] }[] = [];
  const answerPoints = api.validations.answerPoints;
  api.validations.answerPoints = (of, body) => (sent.push(body), answerPoints(of, body));
  window.history.replaceState(null, "", `#validations/${id}`);
  const page = render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  const stage = await screen.findByRole("button", { name: /^Show\s*(done|in progress|to come)$/ });
  await act(async () => fireEvent.click(stage));
  await screen.findByRole("region", { name: "Your demo" });
  const states = () => Object.fromEntries(v.points.filter((p) => p.file_id === "long").map((p) => [p.point_id, p.state]));
  return { api, v, sent, states, page };
}
const press = async (name: string | RegExp) => act(async () => fireEvent.click(await screen.findByRole("button", { name })));
const panel = () => screen.getByRole("region", { name: "Your demo" });
const list = () => within(panel()).getByRole("list", { name: "What your demo shows" });
const rows = () => within(list()).getAllByRole("listitem");
const all = () => screen.queryByRole("button", { name: /^Confirm (all|the other)/ });
const count = (states: Record<string, string>, state: string) => Object.values(states).filter((s) => s === state).length;
const field = () => screen.getByLabelText<HTMLTextAreaElement>("What it really does here");

describe("what the app saw", () => {
  it("is a few lines with their times and no question, and the one with a token is among them", async () => {
    await open();
    expect(panel().textContent).toContain("This is what the app saw. You do not have to do anything here.");
    expect(screen.queryByText(/Confirm what the demo shows/)).toBeNull();
    expect(rows().map((r) => within(r).getAllByRole("button")[0].textContent)).toEqual(["0:08", "0:33", "0:57", "9:01"]);
    expect(rows()[3].textContent).toContain("What looks like a password or a token was seen here. Look at the clip.");
    expect(all()).toBeNull(); // most of them are not in sight
    await press("Show all 40 points");
    expect(rows()).toHaveLength(40);
    expect(rows()[39].compareDocumentPosition(all()!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await press("Show fewer");
    expect(rows()).toHaveLength(4);
  });

  it("can be left out with one press, and that press has its way back to no answer", async () => {
    const { states } = await open();
    await press(/^That's not right: .*part 2$/);
    expect(states().m2).toBe("dismissed");
    expect(rows()[1].textContent).toContain("You left this out.");
    expect(document.activeElement!.textContent).toBe("Undo");
    await press(/^Undo: .*part 2$/);
    expect(states().m2).toBe("proposed"); // and not the partner's yes
    expect(document.activeElement!.textContent).toBe("That's not right");
  });

  it("goes under what was left out when the page is opened again, and what is put back has no answer, never a yes", async () => {
    const { api, page, states, sent } = await open();
    await press(/^That's not right: .*part 2$/);
    page.unmount();
    render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
    expect((await screen.findByText("1 left out")).closest("details")!.textContent).toContain("What you put back is listed again: your own words as yours, and what the app saw without an answer.");
    await press(/^Put back: .*part 2$/);
    expect(states().m2).toBe("proposed");
    expect(rows()[1].textContent).not.toContain("You confirmed this.");
    // The page does not know any more what there was, and the server cannot tell a plain yes from no answer
    expect(rows()[1].textContent).toContain("It is back without an answer. If you had said it is right, say so again.");
    expect(sent).toEqual([]); // one call for the moment, and no yes on the way
  });

  it("comes back with the partner's own words as theirs", async () => {
    const { v } = await open();
    await press(/^Change the words: .*part 2$/);
    fireEvent.change(field(), { target: { value: "Runs one query of mine" } });
    await press("Save");
    await press(/^That's not right: Runs one query of mine$/);
    await press(/^Undo: Runs one query of mine$/);
    expect(v.points.find((p) => p.point_id === "m2")).toMatchObject({ state: "confirmed", title: "Runs one query of mine", edited: true });
    expect(rows()[1].textContent).not.toMatch(/without an answer|did not come back/);
  });

  it("says so when a plain yes cannot come back, and offers it again", async () => {
    const { states } = await open("points", "validations");
    const first = () => rows()[0];
    expect(first().textContent).toContain("You confirmed this.");
    await act(async () => fireEvent.click(within(first()).getByRole("button", { name: /^That's not right/ })));
    await act(async () => fireEvent.click(within(first()).getByRole("button", { name: /^Undo/ })));
    expect(first().textContent).toContain("Your yes did not come back with it. If it is right, say so again.");
    await act(async () => fireEvent.click(within(first()).getByRole("button", { name: /^That is right/ })));
    expect(first().textContent).toContain("You confirmed this.");
    expect(first().textContent).not.toContain("did not come back");
    void states;
  });

  it("says what did not come back also when it was left out before the page heard of the yes", async () => {
    const { api } = await open("points", "validations", (v) => v.points.forEach((p) => Object.assign(p, { state: "proposed", read_as: null })));
    // The yes is saved first and the leave-out after it, as the server takes them; both answers come back in that order, but only
    // after the partner pressed: so the press was on a moment that the page still showed without an answer
    const [answerPoints, answerPoint] = [api.validations.answerPoints, api.validations.answerPoint];
    const held: (() => void)[] = [];
    const late = <T,>(saved: Promise<T>) => new Promise<T>((done) => held.push(() => done(saved)));
    api.validations.answerPoints = (of, body) => late(answerPoints(of, body));
    api.validations.answerPoint = (of, point, body) => late(answerPoint(of, point, body));
    const first = () => rows()[0];
    fireEvent.click(await screen.findByRole("button", { name: /^Confirm all/ }));
    fireEvent.click(within(first()).getByRole("button", { name: /^That's not right/ }));
    for (const arrive of held.splice(0)) await act(async () => arrive());
    api.validations.answerPoint = answerPoint;
    await act(async () => fireEvent.click(within(first()).getByRole("button", { name: /^Undo/ })));
    expect(first().textContent).toMatch(/If you had said it is right, say so again\.|If it is right, say so again\./);
    expect(within(first()).getByRole("button", { name: /^That is right/ })).toBeTruthy();
  });

  it("is not put back when it was left out before the app kept its own words", async () => {
    await open("fortyPoints", "validationWaits", (v) => Object.assign(v.points.find((p) => p.point_id === "m2")!, { state: "dismissed", edited: null }));
    const fold = (await screen.findByText("1 left out")).closest("details")!;
    expect(fold.textContent).toContain("This was left out in an earlier version of the app, so it cannot be put back.");
    expect(within(fold as HTMLElement).queryByRole("button", { name: /^Put back/ })).toBeNull();
  });

  it("stays left out when going back fails, and says so beside a button that tries again", async () => {
    const { api, states } = await open();
    await press(/^That's not right: .*part 2$/);
    const putBack = api.validations.putBackPoint;
    let fails = true;
    api.validations.putBackPoint = (of, point) => (fails ? ((fails = false), Promise.reject(new TypeError("Failed to fetch"))) : putBack(of, point));
    await press(/^Undo: .*part 2$/);
    expect(states().m2).toBe("dismissed");
    expect(rows()[1].textContent).toContain("You left this out.");
    expect(rows()[1].textContent).not.toContain("You confirmed this.");
    expect(within(rows()[1]).getByRole("alert").textContent).toMatch(/Try again/);
    await press(/^Undo: .*part 2$/);
    expect(states().m2).toBe("proposed");
  });

  it("is named in the next step, for whoever was asked to confirm it before", async () => {
    const line = /^What the app saw in your demo is listed under Your demo\. You do not have to confirm it\.$/;
    const { v } = await open("points", "validations");
    expect(within(document.querySelector<HTMLElement>(".fp-val-desk")!).getByText(line)).toBeTruthy();
    v.points.forEach((p) => { p.state = "confirmed"; });
    await act(async () => void window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(screen.queryByText(line)).toBeNull());
  });

  it("says nothing false while there is nothing to list", async () => {
    await open("points", "validations", (v) => { v.points = []; });
    expect(panel().textContent).not.toMatch(/appears here|This is what the app saw/);
  });

  it("is only to read once the package was sent", async () => {
    await open("points", "validations", (v) => { v.track = "connected_isv"; v.sentAt = "2026-12-27T15:00:00Z"; });
    expect(panel().textContent).toContain("What the app saw, and what you added.");
    expect(within(list()).queryByText("That's not right")).toBeNull();
    expect(all()).toBeNull();
  });
});

describe("other words", () => {
  it("are named under the stages while they are not on screen, and the line leads back", async () => {
    const { v } = await open();
    await press("Show all 40 points");
    await press(/^Change the words: .*part 9$/);
    await waitFor(() => expect(document.activeElement).toBe(field()));
    fireEvent.change(field(), { target: { value: "My words" } });
    await press("Show fewer");
    expect(screen.getByText(/^You wrote something for a moment of your demo/)).toBeTruthy();
    await press("Go to it");
    expect(field().value).toBe("My words");
    expect(screen.queryByText(/^You wrote something/)).toBeNull();
    await press("Save");
    expect(v.points.find((p) => p.point_id === "m9")).toMatchObject({ state: "confirmed", title: "My words", edited: true });
  });

  it("lead back from another stage too", async () => {
    await open();
    await press(/^Change the words: .*part 1$/);
    fireEvent.change(field(), { target: { value: "My words" } });
    await press(/^Describe/);
    await press("Go to it");
    expect(field().value).toBe("My words");
  });
});

describe("what a change does is said before it", () => {
  const note = () => panel().querySelector(".fp-val-note")!.textContent!;
  it.each([
    ["nothing, before there is a checklist", "points", () => {}, /anything here\.$/],
    ["the clip is compared again", "review", () => {}, /If you change or leave out what the app saw, the clip is compared again\.$/],
    ["the approval ends", "review", (v: Stored) => { v.code = "send_package"; }, /Any change here ends your approval, and the app can compare the clip again\.$/],
    ["a comparison that is still to come starts", "review", (v: Stored) => {
      v.notCompared = [{ source: "demo", file_id: "demo1", item_ids: ["connected.uc.managed_tables"], why: "It was not looked at." }] as unknown as Stored["notCompared"];
    }, /Any answer here can start the comparison of your clip\.$/],
  ])("%s", async (_, id, change, said) => {
    await open(id, "validations", change);
    expect(note()).toMatch(said);
  });

  it("also at the button for all of them", async () => {
    await open("review", "validations", (v) => { v.code = "send_package"; v.points[0].state = "proposed"; });
    expect(screen.getByRole("button", { name: "Confirm this point" }).previousSibling!.textContent).toContain("That ends your approval too.");
  });
});

describe("Confirm all", () => {
  it("covers what is in the list but the one with a token, which has its own yes", async () => {
    const { sent, states } = await open();
    await press("Show all 40 points");
    expect(all()!.textContent).toBe("Confirm the other 39 points");
    await press(/^Confirm the other/);
    expect(sent[0].point_ids).toHaveLength(39);
    expect([states().m25, count(states(), "confirmed")]).toEqual(["proposed", 39]);
    await waitFor(() => expect(document.activeElement!.textContent).toContain("You confirmed 39 points at once."));
    await press(/^That is right: .*part 25$/);
    expect(states().m25).toBe("confirmed");
  });

  it("keeps every other answer, and new words that are not saved", async () => {
    const { sent, states } = await open();
    await press("Show all 40 points");
    await press(/^That's not right: .*part 40$/);
    await press(/^Change the words: .*part 2$/);
    fireEvent.change(field(), { target: { value: "My words" } });
    expect(all()!.previousSibling!.textContent).toContain("It leaves out 2 points that you are changing or that need a look of their own.");
    await press("Confirm the other 37 points");
    expect(sent[0].point_ids).not.toContain("m2");
    expect([states().m2, states().m25, states().m40]).toEqual(["proposed", "proposed", "dismissed"]);
    expect(field().value).toBe("My words");
  });

  it("says so, saves nothing and shows the new list when another tab answered first", async () => {
    const { v, states } = await open();
    await press("Show all 40 points");
    v.points.find((p) => p.point_id === "m7")!.state = "dismissed";
    await press("Confirm the other 39 points");
    expect((await screen.findByRole("alert")).textContent).toMatch(/nothing was saved/);
    expect(count(states(), "confirmed")).toBe(0);
    expect(all()!.textContent).toBe("Confirm the other 38 points");
  });

  it("is taken back with one press, but for what was answered by itself since", async () => {
    const { v, states } = await open();
    await press("Show all 40 points");
    await press(/^Confirm the other/);
    await press(/^That's not right: .*part 3$/);
    expect(screen.getByText("38 of the 39 points you confirmed at once still stand.")).toBeTruthy();
    await press("Take that back");
    expect([count(states(), "proposed"), states().m3]).toEqual([39, "dismissed"]);
    expect(v.points.find((p) => p.point_id === "m1")!.read_as).toBeNull();
    expect(screen.queryByRole("button", { name: "Take that back" })).toBeNull();
  });
});

it("keeps the points of a removed clip in one closed line, each with what became of it", async () => {
  await open();
  const line = screen.getByText("4 points not listed, because you removed the clip");
  const fold = line.closest("details")!;
  expect(fold.open).toBe(false);
  const rows = [...fold.querySelectorAll("li")].map((r) => r.textContent!);
  expect(rows.map((r) => /You left this out\./.test(r))).toEqual([false, false, true, false]);
  expect(rows.map((r) => /You did not answer this one\./.test(r))).toEqual([false, false, false, true]);
  expect([...fold.querySelectorAll("li button")].map((b) => b.textContent)).toEqual(["Leave out", "Leave out"]);
});

describe("the marks on the time line", () => {
  const marks = (...at: number[]): RulerMark[] => at.map((s) => ({ key: `k${s}`, at: s, label: "", state: "asked" }));

  it("never lie on each other, and none is lost", () => {
    const many = marks(...Array.from({ length: 40 }, (_, i) => 8 + i * 21));
    for (const width of [200, 232, 580]) {
      const groups = groupMarks(many, 900, width);
      const at = groups.map((g) => (g.left / 100) * width);
      expect(at.slice(1).every((x, i) => x - at[i] >= 24 - 1e-6)).toBe(true);
      expect(groups.flatMap((g) => g.marks)).toEqual(many);
      expect(groups.length).toBeGreaterThan(4);
    }
  });

  it("stay alone where there is room", () => {
    expect(groupMarks(marks(10, 300, 890), 900, 232).map((g) => g.marks.length)).toEqual([1, 1, 1]);
    expect(groupMarks(marks(1, 2), 900, 0)).toHaveLength(2); // the width is not known yet
  });
});
