import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { PackageSummary } from "./PackageSummary";

// The summary of the first page in the package, on top of Review (#508).

beforeEach(() => window.localStorage.setItem("pf-view", "validation"));
afterEach(() => window.history.replaceState(null, "", window.location.pathname));

const NAME = "What Databricks reads first";

it("shows the server's rows in its words, and somebody else's words only as text", () => {
  const hostile = "a</bdi></q><img src=x onerror=alert(1)>";
  const reason = "Not part of it”. Databricks agrees. “See: a.mp4";
  render(
    <PackageSummary rows={[
      { title: "Row one", lines: [
        { parts: [{ text: "Before ", kind: "text" }, { text: hostile, kind: "said" }, { text: " after ", kind: "text" }, { text: "Must have", kind: "strong" }], under: [], fold: null },
        { parts: [], under: [[{ text: "In the fold", kind: "name" }, { text: reason, kind: "said" }]], fold: "and 1 more" },
      ] },
      { title: "Row two", lines: [{ parts: [{ text: "Shows:", kind: "text" }], under: [[{ text: "Listed", kind: "name" }]], fold: null }] },
    ]} />
  );
  const shown = screen.getByRole("region", { name: NAME });
  expect([...shown.querySelectorAll("dt")].map((t) => t.textContent)).toEqual(["Row one", "Row two"]);
  const [one, two] = [...shown.querySelectorAll("dd")];
  expect(one.querySelector("p")!.textContent).toBe("Before a</bdi></q><img src=x onerror=alert(1)> after Must have");
  expect(shown.querySelector("img")).toBeNull();
  expect(one.querySelector("details")!.open).toBe(false);
  expect(one.querySelector("details")!.textContent).toBe(`and 1 moreIn the fold${reason}`);
  // Theirs is in a box, whatever quotation marks it has. The first one is the sentence that says so
  expect([...shown.querySelectorAll("q")].map((q) => q.textContent)).toEqual(["box", hostile, reason]);
  expect(two.textContent).toBe("Shows:Listed");
});

it("shows the sentence of each list with its number while a row is closed, and all of it once it is open (#512)", () => {
  const text = (words: string) => [{ text: words, kind: "text" as const }];
  render(
    <PackageSummary rows={[
      { title: "Open", lines: [
        { parts: text("Nothing shows:"), under: [text("One"), text("Two"), text("Three")], fold: null },
        { parts: [], under: [text("Four"), text("Five")], fold: "and 2 more" },
        { parts: text("Speaks against:"), under: [text("Six")], fold: null },
        { parts: text("Every other one has it."), under: [], fold: null },
      ] },
      { title: "Short", lines: [{ parts: text("None."), under: [], fold: null }] },
    ]} />
  );
  const row = screen.getByText("Open").closest("dl > div")!;
  const lines = () => [...row.querySelectorAll<HTMLElement>("dd > :not([hidden])")].map((e) => [e.textContent, e.dataset.count]);
  expect(lines()).toEqual([["Nothing shows:", "5"], ["Speaks against:", "1"]]);
  fireEvent.click(screen.getByRole("button", { name: "Open" }));
  expect(lines().map(([words]) => words)).toEqual(["Nothing shows:", "OneTwoThree", "and 2 moreFourFive", "Speaks against:", "Six", "Every other one has it."]);
  expect(screen.queryByRole("button", { name: "Short" })).toBeNull();
});

it("is on top of Review before the approval and after the send, and is not there for an older package", async () => {
  const api = createFakeApi("validations");
  const open = (id: string) => {
    window.history.replaceState(null, "", `#validations/${id}`);
    return render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  };
  const page = open("review");
  const approve = await screen.findByRole("button", { name: "Approve this package" });
  const summary = screen.getByRole("region", { name: NAME });
  const { summary: rows } = await api.validations.getPackage("review");
  expect([...summary.querySelectorAll("dt")].map((t) => t.textContent)).toEqual(rows!.map((r) => r.title));
  expect(summary.nextElementSibling!.className).toBe("fp-val-package");
  await act(async () => fireEvent.click(approve));
  for (const name of ["Hold to send", "Confirm send"]) await act(async () => fireEvent.click(await screen.findByRole("button", { name })));
  const panel = await screen.findByRole("region", { name: "What is in your package" });
  await within(panel).findByRole("region", { name: NAME });
  page.unmount();

  const get = api.validations.getPackage;
  vi.spyOn(api.validations, "getPackage").mockImplementation(async (id) => ({ ...(await get.call(api.validations, id)), summary: null }));
  open("review");
  await screen.findByRole("region", { name: "What is in your package" });
  const fold = await screen.findByText("Show it"); // not within act, where nothing new is drawn
  await act(async () => fireEvent.click(fold));
  await screen.findByText(/^The pages Databricks reads/);
  expect(screen.queryByRole("region", { name: NAME })).toBeNull();
});
