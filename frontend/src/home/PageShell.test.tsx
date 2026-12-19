import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { PageShell, usePageTheme } from "./PageShell";

// Design spec §5, §6.1, §7.1: Home and Launch share one shell and top bar, outside the
// workstation (no rail, no workstation top bar, no Factory Topology strip).

function links(container: HTMLElement) {
  return within(container)
    .getAllByRole("link")
    .map((a) => [a.textContent, a.getAttribute("href")]);
}

function ThemeProbe() {
  const { theme } = usePageTheme();
  return <p data-testid="probe">{theme}</p>;
}

describe("PageShell", () => {
  afterEach(() => {
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("renders Home's top bar: mark, five in-page links, Open workstation, theme toggle", () => {
    const { container } = render(<PageShell page="home" />);
    const page = container.querySelector(".pf-page")!;
    expect(page.getAttribute("data-page")).toBe("home");
    const bar = screen.getByRole("banner");
    expect(links(bar)).toEqual([
      ["PartyFact", "#home"],
      ["How a run goes", "#run"],
      ["Guardrails", "#layers"],
      ["What comes back", "#back"],
      ["Tracks", "#tracks"],
      ["Before you start", "#before"],
      ["Open workstation", "#workspace"],
    ]);
    expect(within(bar).getByRole("navigation", { name: "On this page" })).toBeTruthy();
    // The toggle is the last control in the bar, after "Open workstation" (§6.1)
    const focusable = [...bar.querySelectorAll("a, button")];
    expect(focusable.at(-1)).toBe(within(bar).getByTestId("theme-toggle"));
    expect(container.querySelector(".pf-main")).toBeTruthy();
    expect(container.querySelector(".codaf-rail, .codaf-topbar, .codaf-shell")).toBeNull();
  });

  it("swaps the in-page links for one 'How it works' link on Launch (§7.1)", () => {
    const { container } = render(<PageShell page="launch" />);
    expect(container.querySelector(".pf-page")!.getAttribute("data-page")).toBe("launch");
    const bar = screen.getByRole("banner");
    expect(links(bar)).toEqual([
      ["PartyFact", "#home"],
      ["How it works", "#home"],
      ["Open workstation", "#workspace"],
    ]);
    expect(within(bar).getByTestId("theme-toggle")).toBeTruthy();
  });

  it("hides the mark's drawing from assistive technology and names the brand in text", () => {
    render(<PageShell page="home" />);
    const mark = screen.getByRole("link", { name: "PartyFact" });
    expect(mark.className).toBe("pf-mark");
    expect(mark.querySelector("svg")!.getAttribute("aria-hidden")).toBe("true");
  });

  it("renders the page content inside main", () => {
    render(
      <PageShell page="home">
        <h1>One request in.</h1>
      </PageShell>
    );
    expect(screen.getByRole("main").textContent).toBe("One request in.");
  });

  it("starts in the stored theme and toggles it for the page and its content", () => {
    window.localStorage.setItem("codaf-theme", "dark");
    render(
      <PageShell page="launch">
        <ThemeProbe />
      </PageShell>
    );
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(screen.getByTestId("probe").textContent).toBe("dark");
    const toggle = screen.getByRole("button", { name: "Switch to light theme" });
    expect(toggle.className).toBe("pf-theme-toggle");
    fireEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("codaf-theme")).toBe("light");
    expect(screen.getByTestId("probe").textContent).toBe("light");
    expect(screen.getByRole("button", { name: "Switch to dark theme" })).toBeTruthy();
  });
});
