import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProvider } from "../api/context";
import { createFakeApi, type FakeApi } from "../api/fake";
import { FloorShell } from "./FloorShell";
import { InteractiveGrid } from "./InteractiveGrid";

// Home (#271): the bare URL opens it (#301) and the brand and ⌘K reach it. It shows what the
// Floor reads (never a number of its own), keeps Lava on Open the Floor (Start the walkthrough on
// a first run), and opens the agent's composer. Its grid lights the cell under a mouse and does
// nothing else.

function renderShell(api: FakeApi, hash: string) {
  window.history.replaceState(null, "", hash);
  return render(
    <ApiProvider api={api}>
      <FloorShell />
    </ApiProvider>
  );
}

const home = () => screen.getByTestId("home");
const count = (label: string) =>
  within(home()).getByText(label, { selector: "dt" }).parentElement?.querySelector("dd")?.textContent;

describe("Home", () => {
  afterEach(() => {
    window.history.replaceState(null, "", window.location.pathname);
    window.localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("opens from the brand with the Floor's own line and counts, and goes back with one Lava action", async () => {
    const { container } = renderShell(createFakeApi("needsApproval"), "#floor/run/run_05conn");
    const bar = container.querySelector("header.fp-bar") as HTMLElement;
    const brand = within(bar).getByRole("link", { name: "PartyFact" });
    // The brand is every page's h1; the link leaves the focused run behind
    expect(within(bar).getByRole("heading", { level: 1 }).contains(brand)).toBe(true);
    expect(brand.getAttribute("href")).toBe("#home");

    // The focused run has drawn (its detail takes focus as it opens); then the owner tabs up
    await waitFor(() => expect(document.activeElement?.classList.contains("fp-detail")).toBe(true));
    brand.focus();
    fireEvent.click(brand);
    await waitFor(() => expect(within(home()).getByTestId("home-next").textContent).toContain("7 runs are waiting for you."));
    // The display line heads Home; the brand stays the h1, says where you are, and keeps focus
    expect(within(home()).getByRole("heading", { level: 2 }).textContent).toBe("Say what to validate. Get a pull request.");
    expect(brand.getAttribute("aria-current")).toBe("page");
    expect(document.activeElement).toBe(brand);
    // The same numbers the Floor's sections count (six approvals and a stopped run wait)
    expect([count("Needs you"), count("Working"), count("Shipped")]).toEqual(["7", "2", "1"]);
    // Lava is Open the Floor alone: the Next line's Review is the Floor itself
    expect(container.querySelectorAll(".fp-home-open, .fp-next-action")).toHaveLength(1);
    expect(within(home()).queryByRole("button", { name: "Review" })).toBeNull();
    expect(screen.queryByRole("region", { name: /Needs you/ })).toBeNull();

    fireEvent.click(within(home()).getByRole("link", { name: "Open the Floor" }));
    await waitFor(() => expect(screen.getByRole("region", { name: /Needs you/ })).toBeTruthy());
    expect(window.location.hash).toBe("#floor");
  });

  it("shows no number it could not read, and its Next line acts in place, quietly", async () => {
    const api = createFakeApi("runsInFlight");
    api.fake.world.failures["GET /api/floor"] = { status: 503, body: { detail: "Not answering." } };
    const { container } = renderShell(api, "#home");
    await waitFor(() => expect(within(home()).getByTestId("home-next").textContent).toContain("Can't reach PartyFact."));
    expect([count("Needs you"), count("Working"), count("Shipped")]).toEqual(["—Unknown", "—Unknown", "—Unknown"]);
    expect(within(home()).getByRole("button", { name: /^Connections:/ }).textContent).toBe("DatabricksCan't tellGitHubCan't tell");

    const retry = within(home()).getByRole("button", { name: "Try again" });
    expect(retry.classList.contains("fp-next-action")).toBe(false);
    delete api.fake.world.failures["GET /api/floor"];
    await act(async () => {
      fireEvent.click(retry);
    });
    await waitFor(() => expect(count("Working")).toMatch(/^\d+$/));
    expect(container.querySelectorAll(".fp-next-action")).toHaveLength(0);
  });

  it("greets a new owner at the bare URL with the walkthrough's first step, and starts it on the Floor (#301)", async () => {
    const { container } = renderShell(createFakeApi("firstRun"), "");
    await waitFor(() => expect(within(home()).getByTestId("home-next").textContent).toContain("Connect"));
    expect(window.location.hash).toBe("#home");
    // The one Lava says where the walkthrough is; the line's sign-in is offered though it has no button
    const start = within(home()).getByRole("link", { name: "Start the walkthrough" });
    expect(start.getAttribute("href")).toBe("#floor");
    expect(container.querySelectorAll(".fp-home-open, .fp-next-action")).toHaveLength(1);
    fireEvent.click(within(home()).getByRole("button", { name: "Connect GitHub" }));
    expect(window.location.hash).toBe("#home/connections");
    expect(screen.getByRole("dialog", { name: "Connections" })).toBeTruthy();

    fireEvent.keyDown(document.activeElement ?? window, { key: "Escape" });
    await waitFor(() => expect(window.location.hash).toBe("#home"));
    fireEvent.click(within(home()).getByRole("link", { name: "Start the walkthrough" }));
    await waitFor(() => expect(container.querySelector("section.fp-first[data-mode=stage]")).not.toBeNull());
  });

  it("opens the agent's composer, and ⌘K goes Home and back", async () => {
    window.localStorage.setItem("pf-agent-panel", "pill");
    renderShell(createFakeApi("prShipped"), "#home");
    await waitFor(() => expect(within(home()).getByTestId("home-next").textContent).not.toContain("Checking"));
    const agent = screen.getByRole("complementary", { name: "Agent" });
    expect(agent.dataset.size).toBe("pill");

    fireEvent.click(within(home()).getByRole("button", { name: "Tell the agent what to validate" }));
    expect(agent.dataset.size).toBe("dock");
    expect(document.activeElement).toBe(within(agent).getByRole("textbox", { name: "Message to the agent" }));

    const palette = (label: string) => {
      fireEvent.keyDown(window, { key: "k", metaKey: true });
      fireEvent.click(screen.getByRole("option", { name: new RegExp(`${label}$`) }));
    };
    palette("Open the Floor");
    expect(window.location.hash).toBe("#floor");
    palette("Home");
    expect(window.location.hash).toBe("#home");
    // An action taken on Home says how it went, on Home
    palette("Pause new runs");
    expect(await within(home()).findByRole("status")).toBeTruthy();
  });

  it("keeps the page under a covering agent panel dimmed and inert when it switches", async () => {
    const { container } = renderShell(createFakeApi("prShipped"), "#floor");
    await waitFor(() => expect(screen.getByTestId("next-line").textContent).not.toContain("Checking"));
    const agent = screen.getByRole("complementary", { name: "Agent" });
    expect(agent.dataset.size).toBe("dock");
    fireEvent.click(within(agent).getByRole("button", { name: "Wide" }));
    const stage = () => container.querySelector(".fp-stage") as HTMLElement;
    expect(stage().hasAttribute("inert")).toBe(true);
    fireEvent.click(within(container.querySelector("header.fp-bar") as HTMLElement).getByRole("link", { name: "PartyFact" }));
    await waitFor(() => expect(screen.getByTestId("home")).toBeTruthy());
    expect([stage().hasAttribute("inert"), stage().dataset.agentCover]).toEqual([true, ""]);
  });
});

describe("Home's grid", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function Page() {
    const edge = useRef<HTMLHeadingElement | null>(null);
    const stop = useRef<HTMLElement | null>(null);
    const block = useRef<HTMLDivElement | null>(null);
    return (
      <div data-testid="page">
        <div ref={block}>
          <h1 ref={edge}>Title</h1>
        </div>
        <section ref={stop}>Strip</section>
        <InteractiveGrid alignRef={edge} stopRef={stop} frameRef={block} />
      </div>
    );
  }

  const point = (type: string, pointerType: string, x = 0, y = 0) => {
    const e = new MouseEvent(type, { bubbles: true, clientX: x, clientY: y });
    Object.defineProperty(e, "pointerType", { value: pointerType });
    return e;
  };

  it("lights the cell under a mouse, never under a touch, and stays still with reduced motion", () => {
    // jsdom lays nothing out: the strip's top is 0, so the grid would stop at once
    const rect = (top: number) => ({ top, left: 0, right: 0, bottom: top, width: 0, height: 0, x: 0, y: top }) as DOMRect;
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      return rect(this.tagName === "SECTION" ? 480 : 0);
    });
    const { getByTestId, container, unmount } = render(<Page />);
    const page = getByTestId("page");
    const lit = () => [...container.querySelectorAll(".fp-grid-cell[data-lit]")].map((c) => [c.getAttribute("x"), c.getAttribute("y")]);

    act(() => void page.dispatchEvent(point("pointermove", "touch", 100, 60)));
    expect(container.querySelectorAll(".fp-grid-cell")).toHaveLength(0);
    act(() => void page.dispatchEvent(point("pointermove", "mouse", 100, 60)));
    expect(lit()).toEqual([["97", "49"]]);
    expect(container.querySelector(".fp-grid-mark")).toBeTruthy();
    // Below the grid's last line (the strip) nothing lights, and leaving lets the cell fade
    act(() => void page.dispatchEvent(point("pointermove", "mouse", 100, 500)));
    expect(lit()).toEqual([]);
    expect(container.querySelectorAll(".fp-grid-cell")).toHaveLength(1);
    expect(container.querySelector(".fp-grid-mark")).toBeNull();
    expect(container.querySelector("svg.fp-grid")?.getAttribute("aria-hidden")).toBe("true");
    unmount();

    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), addEventListener() {}, removeEventListener() {} }));
    const still = render(<Page />);
    act(() => void still.getByTestId("page").dispatchEvent(point("pointermove", "mouse", 100, 60)));
    expect(still.container.querySelectorAll(".fp-grid-cell")).toHaveLength(0);
    expect(still.container.querySelector("pattern")).toBeTruthy();
  });

  it("registers the framed block at rest, and keeps the pointer's corners off it", () => {
    // The framed block spans x 0-720, y 200-400; the strip starts at 480
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.tagName === "SECTION") return { top: 480, left: 0, right: 0, bottom: 480, width: 0, height: 0 } as DOMRect;
      if (this.tagName === "DIV" && !this.dataset.testid) {
        return { top: 200, left: 0, right: 720, bottom: 400, width: 720, height: 200 } as DOMRect;
      }
      return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 } as DOMRect;
    });
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
    const { getByTestId, container } = render(<Page />);
    // On the lines one cell clear of the block: above 200 - 16 is 144; below 400 + 12 is 432
    expect(container.querySelector(".fp-grid-frame")?.getAttribute("d")).toBe("M1 156V145H12M709 432H720V421");
    act(() => void getByTestId("page").dispatchEvent(point("pointermove", "mouse", 100, 250)));
    expect(container.querySelectorAll(".fp-grid-cell[data-lit]")).toHaveLength(1);
    expect(container.querySelector(".fp-grid-mark")).toBeNull();
    act(() => void getByTestId("page").dispatchEvent(point("pointermove", "mouse", 100, 60)));
    expect(container.querySelector(".fp-grid-mark")).toBeTruthy();
  });
});
