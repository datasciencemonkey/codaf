import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { groupMarks, type RulerMark } from "./DemoPlayer";

// Many points confirmed with one press, by a person who saw them (#532).

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => {
  window.history.replaceState(null, "", window.location.pathname);
  window.sessionStorage.clear();
});

async function open(id = "fortyPoints") {
  const api = createFakeApi("validationWaits");
  const v = api.fake.world.validations.list.find((x) => x.id === id)!;
  const sent: { state: string; point_ids: string[] }[] = [];
  const answerPoints = api.validations.answerPoints;
  api.validations.answerPoints = (of, body) => (sent.push(body), answerPoints(of, body));
  window.history.replaceState(null, "", `#validations/${id}`);
  const page = render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  await screen.findByRole("button", { name: "Yes, that is right" });
  const states = () => Object.fromEntries(v.points.filter((p) => p.file_id === "long").map((p) => [p.point_id, p.state]));
  return { api, v, sent, states, page };
}
const press = async (name: string | RegExp) => act(async () => fireEvent.click(await screen.findByRole("button", { name })));
const list = () => screen.getByRole("region", { name: "Also without your answer" });
const rest = () => screen.getByRole("button", { name: /^Confirm the rest/ });
const count = (states: Record<string, string>, state: string) => Object.values(states).filter((s) => s === state).length;

describe("Confirm the rest", () => {
  it("stands after the whole list, and covers what is in it but the one with a token", async () => {
    const { sent, states } = await open();
    expect(within(list()).getByRole("heading").textContent).toMatch(/^Also without your answer: 39 points/);
    expect(document.querySelector(".fp-val-review")!.textContent).toContain("1 of 40, at 0:08"); // not the clip that was removed
    const rows = within(list()).getAllByRole("listitem");
    expect(rows).toHaveLength(39);
    expect(rows[38].compareDocumentPosition(rest()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(rest().textContent).toBe("Confirm the rest: 39 points");
    expect(rows.filter((r) => /answer this one by itself/.test(r.textContent!))).toHaveLength(1);
    await press(/^Confirm the rest/);
    expect(sent[0].point_ids).toHaveLength(39);
    expect(states().m25).toBe("proposed");
    expect(count(states(), "confirmed")).toBe(39);
    // What is left is asked about by itself, and nothing is offered for a rest of none
    expect(document.querySelector(".fp-val-review")!.textContent).toMatch(/25 of 40.*What looks like a password or a token was seen here/);
    expect(screen.queryByRole("button", { name: /^Confirm the rest/ })).toBeNull();
    expect(document.activeElement!.textContent).toContain("Is this right?");
  });

  it("can be reached from the top of the list, which confirms nothing", async () => {
    const { sent, states } = await open();
    await press("Go to the end of the list");
    expect(document.activeElement!.textContent).toBe("The one at the top is among them. You can take it back.");
    await press(/^Confirm the rest/); // the second half of a double press
    expect([sent, count(states(), "confirmed")]).toEqual([[], 0]);
    await act(async () => void (await new Promise((done) => window.setTimeout(done, 510))));
    await press(/^Confirm the rest/);
    expect(count(states(), "confirmed")).toBe(39);
    expect(screen.queryByRole("heading", { name: /^Also without/ })).toBeNull();
  });

  it("keeps every other answer, and new words that are not saved", async () => {
    const { v, sent, states } = await open();
    await press(/^No, leave it out: .*part 40$/);
    await press("No, leave it out"); // the first
    await press("Change the words"); // of the second
    fireEvent.change(screen.getByLabelText("What it really does here"), { target: { value: "My words" } });
    expect(rest().textContent).toBe("Confirm the rest: 36 points");
    expect(list().textContent).toContain("Not the one at the top: its new words are not saved.");
    await press(/^Look at .*part 5$/); // the change is in the list now, and still not covered
    expect(list().textContent).toContain("You changed the words of this one and did not save them.");
    await press("Yes, that is right");
    await press(/^Confirm the rest: 35/);
    expect(sent[0].point_ids).not.toContain("m2");
    expect([states().m1, states().m2, states().m25, states().m40]).toEqual(["dismissed", "proposed", "proposed", "dismissed"]);
    expect((screen.getByLabelText("What it really does here") as HTMLTextAreaElement).value).toBe("My words");
    await press("Save and confirm");
    expect(v.points.find((p) => p.point_id === "m2")).toMatchObject({ state: "confirmed", title: "My words", edited: true });
  });

  it("says so, saves nothing and shows the new list when another tab answered first", async () => {
    const { v, states } = await open();
    v.points.find((p) => p.point_id === "m7")!.state = "dismissed";
    await press(/^Confirm the rest: 39/);
    expect((await screen.findByRole("alert")).textContent).toMatch(/nothing was saved/);
    expect(count(states(), "confirmed")).toBe(0);
    expect(rest().textContent).toBe("Confirm the rest: 38 points");
  });

  it("is taken back with one press, but for what was answered by itself since", async () => {
    const { v, states } = await open();
    await press(/^Confirm the rest/);
    expect(screen.getByText("You confirmed 39 points at once.")).toBeTruthy();
    await press("Yes, that is right"); // the last one: the page moves on, and the way back stays
    await screen.findByRole("heading", { name: /^Confirm the partner type/ });
    await press(/^Leave out: .*part 3$/);
    expect(screen.getByText("38 of the 39 points you confirmed at once still stand.")).toBeTruthy();
    await press("Take that back");
    await screen.findByRole("heading", { name: /^Confirm what the demo shows/ });
    expect(count(states(), "proposed")).toBe(38);
    expect([states().m3, states().m25]).toEqual(["dismissed", "confirmed"]);
    expect(v.points.find((p) => p.point_id === "m1")!.read_as).toBeNull();
    expect(screen.queryByRole("button", { name: "Take that back" })).toBeNull();
  });

  it("is not there for one point", async () => {
    const { v } = await open();
    await act(async () => {
      v.points = v.points.filter((p) => ["m1", "old0"].includes(p.point_id));
      window.dispatchEvent(new Event("focus"));
    });
    expect(screen.queryByRole("region", { name: "Also without your answer" })).toBeNull();
  });
});

it("keeps the points of a removed clip in one closed line, each with what became of it", async () => {
  await open();
  await press(/^Confirm the rest/);
  const main = screen.getByRole("list", { name: "What your demo shows" });
  expect(within(main).getAllByRole("listitem")).toHaveLength(39);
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
