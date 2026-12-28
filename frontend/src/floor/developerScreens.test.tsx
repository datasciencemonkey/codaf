import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";

// The developer screens are a chunk of their own (#394): who asks for it, the wait, and a load
// that fails. Every other shell test has them loaded already (testSetup.ts).

const chunk = vi.hoisted(() => ({ asked: 0, settle: [] as ((ok: boolean) => void)[] }));
vi.mock("../editions", async () => {
  const { lazyPart } = await import("./lazyPart");
  const { DeveloperView } = await import("./DeveloperView");
  // Forgotten after each test, as a new page would
  let part: ReturnType<typeof make>;
  const make = () =>
    lazyPart(() => {
      chunk.asked += 1;
      return new Promise<typeof DeveloperView>((resolve, reject) =>
        chunk.settle.push((ok) => (ok ? resolve(DeveloperView) : reject(new Error("Failed to fetch dynamically imported module"))))
      );
    });
  const developerView = {
    get loaded() {
      return (part ??= make()).loaded;
    },
    load: () => (part ??= make()).load(),
    forget: () => (part = make()),
  };
  return { developerView, ValidationHome: (await import("../validation/ValidationHome")).ValidationHome };
});

const open = (api: FakeApi, hash = "") => {
  window.history.replaceState(null, "", hash || window.location.pathname);
  return act(async () =>
    render(
      <ApiProvider api={api}>
        <FloorShell />
      </ApiProvider>
    )
  );
};
const arrives = (ok: boolean) => act(async () => chunk.settle.shift()!(ok));
const pick = (name: string) => act(async () => fireEvent.click(within(screen.getByRole("group", { name: "View" })).getByRole("button", { name })));
const composer = () => screen.getByRole("textbox", { name: "Message to the agent" }) as HTMLTextAreaElement;

describe("the developer screens' chunk", () => {
  beforeEach(async () => {
    const { developerView } = (await import("../editions")) as unknown as { developerView: { forget(): void } };
    developerView.forget();
    chunk.asked = 0;
    chunk.settle = [];
  });
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
  });

  it("is never asked for in a partner's build, whatever view was stored; nor in a developer build before that view is chosen", async () => {
    // testSetup.ts stored "developer"
    const partner = createFakeApi("runsInFlight");
    partner.fake.world.me.developer_mode = false;
    const { unmount } = await open(partner, "#floor/run/run_05conn");
    expect(screen.getByTestId("validation-home")).toBeTruthy();
    unmount();
    window.localStorage.setItem("pf-view", "validation");
    await open(createFakeApi("runsInFlight"));
    expect(screen.getByRole("group", { name: "View" })).toBeTruthy();
    expect(chunk.asked).toBe(0);
  });

  it("waits quietly, then shows the Floor; each of its views is read once", async () => {
    const api = createFakeApi("runsInFlight");
    await open(api, "#floor");
    expect(screen.getByRole("main").getAttribute("aria-busy")).toBe("true");
    expect(screen.queryByRole("alert")).toBeNull();
    // A browser that may be on its first run: the panel waits, so it can't flash in and out
    expect(screen.queryByRole("complementary", { name: "Agent" })).toBeNull();
    await arrives(true);
    expect(screen.getByTestId("next-line").textContent).toContain("runs working");
    expect(screen.getByRole("complementary", { name: "Agent" })).toBeTruthy();
    const reads = ["GET /api/me", "GET /api/agent", "GET /api/floor", "GET /api/floor/stats", "GET /api/approvals", "GET /api/connections"];
    expect(reads.map((r) => [r, api.fake.requests.filter((q) => q.split("?")[0] === r).length])).toEqual(reads.map((r) => [r, 1]));
  });

  it("says so when it can't be loaded, and keeps the chat and the draft through the failures and the retry that works", async () => {
    window.localStorage.setItem("pf-view", "validation");
    await open(createFakeApi("runsInFlight"));
    const box = composer();
    fireEvent.change(box, { target: { value: "a draft" } });

    await pick("Developer");
    await arrives(false);
    expect(screen.getByRole("alert").textContent).toContain("The developer view didn't load. Check your connection, then try again.");
    // Nothing that would open a developer screen is offered meanwhile
    expect(screen.queryByRole("button", { name: /^Connections/ })).toBeNull();
    expect(within(screen.getByRole("complementary", { name: "Agent" })).queryByRole("button", { name: /^Run/ })).toBeNull();
    const retry = screen.getByRole("button", { name: "Try again" });
    await act(async () => fireEvent.click(retry));
    expect(retry.textContent).toBe("Trying again…");
    // A second press while it tries asks for nothing more
    await act(async () => fireEvent.click(retry));
    expect(chunk.asked).toBe(2);
    await arrives(false);
    expect(screen.getByRole("alert").textContent).toContain("still didn't load. Try again, or reload the page.");

    // The validation view is still there to go to, and coming back tries by itself
    await pick("Validation");
    expect(screen.getByTestId("validation-home")).toBeTruthy();
    await pick("Developer");
    expect(chunk.asked).toBe(3);
    await arrives(true);
    expect(screen.getByTestId("home-next").textContent).toContain("runs working");
    expect(composer()).toBe(box);
    expect(box.value).toBe("a draft");
  });
});
