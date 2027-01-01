import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";

// A point can have more text than a title holds, and all of it is sent (#442).

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

// An emoji across the 200th character: cut in half, the server would refuse it
const LONG = `${"a".repeat(199)}\u{1F600} ${"reads a table ".repeat(20)}THE END`;

async function ask(title: string, detail: string | null) {
  const api = createFakeApi("validations");
  const v = api.fake.world.validations.list.find((x) => x.id === "points")!;
  const point = v.points.find((p) => p.state === "proposed")!;
  Object.assign(point, { title, detail });
  window.history.replaceState(null, "", "#validations/points");
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  await screen.findByRole("button", { name: change(title) });
  return { asked: () => screen.getByRole("list", { name: "What your demo shows" }).textContent!, now: () => v.points.find((p) => p.point_id === point.point_id)! };
}
const change = (title: string) => `Change the words: ${title}`;
const press = async (name: string) => act(async () => fireEvent.click(await screen.findByRole("button", { name })));
const field = () => screen.getByLabelText("What it really does here") as HTMLTextAreaElement;
const type = (value: string) => fireEvent.change(field(), { target: { value } });

it("offers all of a long point to change, and keeps all of it", async () => {
  const { asked, now } = await ask([...LONG].slice(0, 200).join(""), LONG);
  expect(asked().split("THE END")).toHaveLength(2); // whole, and once
  await press(change([...LONG].slice(0, 200).join("")));
  expect(field().value).toBe(LONG);
  expect(field().maxLength).toBe(2000);
  type(`${LONG}, and more`);
  await press("Save");
  expect(now()).toMatchObject({ title: `${"a".repeat(199)}\u{1F600}`, detail: `${LONG}, and more`, edited: true, read_as: LONG });
});

it("does not keep the end of a long point that was cut off by the partner", async () => {
  const title = [...LONG].slice(0, 200).join("");
  const { now } = await ask(title, LONG);
  await press(change(title));
  type(title);
  await press("Save");
  expect(now()).toMatchObject({ title, detail: "", edited: true, read_as: LONG });
});

it("shows a title and a detail that say different things, both", async () => {
  const { asked } = await ask("Reads a table", "With OAuth");
  expect(asked()).toContain("Reads a tableWith OAuth");
  await press(change("Reads a table"));
  expect(field().value).toBe("Reads a table\nWith OAuth");
});

it("shows both in the demo panel too", async () => {
  const api = createFakeApi("validations");
  const v = api.fake.world.validations.list.find((x) => x.id === "review")!;
  v.points[0] = { ...v.points[0], detail: "With OAuth" };
  window.history.replaceState(null, "", "#validations/review");
  render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  const [show] = await screen.findAllByRole("button", { name: /^Show/ }); // the stage
  await act(async () => fireEvent.click(show));
  const row = screen.getByRole("button", { name: `That's not right: ${v.points[0].title}` }).closest("li")!;
  expect(row.textContent).toContain(`${v.points[0].title}With OAuth`);
});
