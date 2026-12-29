import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "../floor/FloorShell";
import { FRAMEWORK, FRAMEWORK_PAGE, reviewedAgainst, REVIEWS_PAGE } from "./framework";
import { ON_ITS_WAY_MS } from "./UnseenList";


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

  it("tells what the review is based on, and what to record, and leads to the card for what depends on it", async () => {
    const api = createFakeApi("validations");
    open(api, "/record");
    const link = await screen.findByRole("link", { name: new RegExp(`^${FRAMEWORK.replace(/[()]/g, "\\$&")}`) });
    expect(link.getAttribute("href")).toBe(FRAMEWORK_PAGE);
    expect(link.closest("p")!.textContent!.replace(" (opens in a new tab)", "")).toBe(reviewedAgainst("connected_isv"));
    expect(screen.queryByRole("checkbox")).toBeNull();
    // The recording can be chosen at any time, and stays the one Lava fill
    expect((await desk().findByRole("button", { name: "Choose a recording" })).className).toContain("fp-next-action");
    // Above everything else in the step, for whoever has one already
    expect(document.querySelector(".fp-val-upload")!.compareDocumentPosition(document.querySelector(".fp-val-plan")!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);

    expect(desk().queryByRole("radiogroup")).toBeNull();
    expect(desk().getByText(/^Only if your product does this/)).toBeTruthy();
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

    // The card opens with its fields, and what it says is in the plan
    await press("Say what it does");
    fireEvent.click(await screen.findByRole("checkbox", { name: /^Show answers from Genie/ }));
    await press("Show the summary");
    await screen.findByRole("button", { name: "Accept" });
    await act(async () => new Promise((done) => setTimeout(done, ON_ITS_WAY_MS + 50))); // in sight long enough to count as read
    await press("Accept");
    expect(await desk().findByRole("heading", { name: "Genie and agents" })).toBeTruthy();
    expect(desk().getByText(/open the link\.$/).textContent).toContain("Only a recording can show this.");
    expect(desk().queryByText(/^Only if your product does this/)).toBeNull();
    expect(desk().queryByRole("button", { name: "Say what it does" })).toBeNull();
    await waitFor(() => expect(document.activeElement?.id).toBe("val-next"));
  });

  it("gives a short general plan without a type, and the type's own once it is chosen", async () => {
    open(createFakeApi("validations"), "/upload");
    await screen.findByRole("heading", { name: /^Upload a recording/ });
    await desk().findByText("Use it the way a customer would.");
    expect(document.querySelector(".fp-val-basis")!.textContent).toContain("Each partner type has a checklist here.");
    await press("Choose your partner type");
    const type = await screen.findByRole("radio", { name: /^Connected product/ });
    expect((document.activeElement as HTMLElement).textContent).toBe("Acme Loader, by Acme");
    await act(async () => void fireEvent.click(type));
    await screen.findByRole("checkbox", { name: "Use Lakebase" });
    await press("Show the summary");
    await screen.findByRole("button", { name: "Accept" });
    await act(async () => new Promise((done) => setTimeout(done, ON_ITS_WAY_MS + 50))); // in sight long enough to count as read
    await press("Accept");
    expect(await desk().findByRole("heading", { name: "Connect it to Databricks" })).toBeTruthy();
    expect(desk().queryByText("Use it the way a customer would.")).toBeNull();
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
