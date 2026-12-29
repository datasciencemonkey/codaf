import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { FRAMEWORK, FRAMEWORK_PAGE, reviewedAgainst, REVIEWS_PAGE } from "./framework";


describe("before the first upload", () => {
  const open = (api: FakeApi, path: string) => {
    window.history.replaceState(null, "", `#validations${path}`);
    return render(<ApiProvider api={api}><FloorShell /></ApiProvider>);
  };
  const desk = () => within(document.querySelector<HTMLElement>(".fp-val-desk")!);
  const press = async (name: string | RegExp) => {
    const found = await screen.findByRole("button", { name });
    await act(async () => fireEvent.click(found));
  };
  const pick = async (question: RegExp, answer: string) => {
    const group = await desk().findByRole("radiogroup", { name: question });
    fireEvent.click(within(group).getByRole("radio", { name: answer }));
  };
  const copied = vi.fn(async () => {});

  beforeEach(() => {
    window.localStorage.setItem("pf-view", "validation");
    vi.stubGlobal("navigator", Object.assign(Object.create(window.navigator), { clipboard: { writeText: copied } }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    copied.mockClear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", window.location.pathname);
  });

  it("tells what the review is based on, asks at most three questions, and turns the answers into a plan", async () => {
    const api = createFakeApi("validations");
    open(api, "/record");
    const link = await screen.findByRole("link", { name: new RegExp(`^${FRAMEWORK.replace(/[()]/g, "\\$&")}`) });
    expect(link.getAttribute("href")).toBe(FRAMEWORK_PAGE);
    expect(link.closest("p")!.textContent!.replace(" (opens in a new tab)", "")).toBe(reviewedAgainst("connected_isv"));
    expect(screen.queryByRole("checkbox")).toBeNull();
    // The recording can be chosen at any time, and stays the one Lava fill
    expect((await desk().findByRole("button", { name: "Choose a recording" })).className).toContain("fp-next-action");
    expect(desk().getAllByRole("radiogroup").length).toBe(3);
    expect(desk().queryByRole("heading", { name: "What to record" })).toBeNull();
    // Above everything else in the step, for whoever has one already
    expect(document.querySelector(".fp-val-upload")!.compareDocumentPosition(document.querySelector(".fp-val-plan")!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);

    // Saved one by one: the questions stay until the last one is saved
    await pick(/show answers from Genie/, "Yes");
    await pick(/on its own/, "No");
    fireEvent.change(desk().getByRole("textbox", { name: /^Why not/ }), { target: { value: "Not used." } });
    const second = "PUT /api/validations/record/facts/runs_unattended";
    api.fake.world.failures[second] = { status: 503, body: { detail: { code: "database_unavailable", message: "Try again." } } };
    await press("Save answers");
    await desk().findByText("1 of 2 answers saved. The rest are still here.");
    delete api.fake.world.failures[second];
    await press("Save the rest");
    const title = await desk().findByRole("heading", { name: "What to record" });
    expect(document.activeElement).toBe(title);
    expect(desk().queryByRole("radiogroup")).toBeNull();
    expect(desk().getByRole("heading", { name: "Genie and agents" })).toBeTruthy();
    expect(desk().getByText(/open the link\.$/).textContent).toContain("Only a recording can show this.");
    // Code and logs are named in one place, and right there it says that they are not needed
    const others = desk().getByText(/^\d+ things a video cannot show$/).closest("details")!;
    expect(others.textContent).toContain("You can share these later. You do not need to.With your code or your logs");
    others.remove();
    expect(document.querySelector(".fp-val-desk")!.textContent).not.toMatch(/your (code|logs)/);

    await press("Copy the list");
    const text = String(copied.mock.calls.at(-1)?.at(0));
    expect(text).toMatch(/^What to record for Acme Scribe\n\nShow the product being connected[^\n]*\nRecord one short clip/);
    expect(text).toContain("up to 24 MB. All clips together: up to 15 minutes.");
    expect(text).toContain("\n1. Connect it to Databricks\n- ");
  });

  it("goes to the plan when the questions are skipped, and stays there after a reload", async () => {
    const { unmount } = open(createFakeApi("validations"), "/record");
    await press("Skip to the list");
    expect(document.activeElement).toBe(await desk().findByRole("heading", { name: "What to record" }));
    unmount();
    open(createFakeApi("validations"), "/record");
    await screen.findByRole("heading", { name: "What to record" });
  });

  it("gives a short general plan without a type, and the type's own once it is chosen", async () => {
    open(createFakeApi("validations"), "/upload");
    await screen.findByRole("heading", { name: /^Upload a recording/ });
    await desk().findByText("Use it the way a customer would.");
    expect(document.querySelector(".fp-val-basis")!.textContent).toContain("Each partner type has a checklist here.");
    // The keyboard goes into the form, back to its button, and on to what the choice brings
    await press("Choose your partner type");
    expect((document.activeElement as HTMLInputElement).type).toBe("radio");
    await press("Cancel");
    expect(document.activeElement).toBe(desk().getByRole("button", { name: "Choose your partner type" }));
    await press("Choose your partner type");
    fireEvent.click(desk().getByRole("radio", { name: /^Connected product/ }));
    await press("Confirm Connected product");
    expect(document.activeElement).toBe(await desk().findByRole("heading", { name: /questions? first$/ }));
    expect(desk().queryByText("Use it the way a customer would.")).toBeNull();
    expect(desk().getByRole("button", { name: "Choose a recording" })).toBeTruthy();
  });

  it("links the page about the reviews too, for a type that the framework's own page does not name", async () => {
    const api = createFakeApi("validations");
    api.fake.world.validations.list.find((v) => v.id === "record")!.track = "mcpm";
    open(api, "/record");
    expect((await screen.findByRole("link", { name: /^How Databricks reviews MCP servers/ })).getAttribute("href")).toBe(REVIEWS_PAGE);
  });

  it("folds the plan away once a demo is there", async () => {
    const api = createFakeApi("validations");
    api.fake.world.validations.list.find((v) => v.id === "diagram")!.track = "connected_isv";
    open(api, "/diagram");
    const fold = (await screen.findByText("What to record in another clip")).closest("details")!;
    expect(fold.open).toBe(false);
    expect(document.querySelector(".fp-val-desk .fp-val-plan, .fp-val-basis")).toBeNull();
  });
});
