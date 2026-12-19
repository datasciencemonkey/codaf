/// <reference types="vite/client" />
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App";
import mainSrc from "../main.tsx?raw";
import { Root } from "./Root";

// Design spec §5 routing, end to end through the real workstation component: the bare URL opens
// Home (O-1), #launch opens Launch, and every workstation hash opens the view it always did.

function go(hash: string) {
  window.history.replaceState(null, "", hash === "" ? window.location.pathname : hash);
}

function navigate(hash: string) {
  act(() => {
    go(hash);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
}

// Fixture mode (no live fetches): the same App main.tsx mounts, fed empty data
const workstation = <App initialAttention={[]} initialPreferences={[]} />;

function pageOf(container: HTMLElement): string | null {
  return container.querySelector(".pf-page")?.getAttribute("data-page") ?? null;
}

describe("Root route switch", () => {
  afterEach(() => {
    go("");
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("is what main.tsx mounts", () => {
    expect(mainSrc).toContain('import { Root } from "./home/Root";');
    expect(mainSrc).toMatch(/<StrictMode>\s*<Root \/>\s*<\/StrictMode>/);
  });

  it("opens Home on the bare URL, outside the workstation shell", () => {
    go("");
    const { container } = render(<Root workstation={workstation} />);
    expect(pageOf(container)).toBe("home");
    expect(container.querySelector(".codaf-shell, .codaf-rail, .codaf-topbar")).toBeNull();
    // Home's stage draws the illustrative event, labelled as such (§3, §15)
    expect(screen.getByRole("img", { name: /^Illustrative run, synthetic data\./ })).toBeTruthy();
  });

  it("opens Home on #home and Launch on #launch", () => {
    go("#home");
    const home = render(<Root workstation={workstation} />);
    expect(pageOf(home.container)).toBe("home");
    home.unmount();
    go("#launch");
    const launch = render(<Root workstation={workstation} />);
    expect(pageOf(launch.container)).toBe("launch");
  });

  it.each([
    ["#attention", "Attention Queue"],
    ["#workspace", "Chat"],
    ["#factories", "Factories & Runs"],
    ["#terminal", "Browser Terminal"],
    ["#settings", "Settings"],
    ["#settings/preferences", "Settings"],
    ["#setup", "Settings"],
    ["#/factories", "Factories & Runs"],
    ["#bogus", "Attention Queue"],
  ])("keeps %s on the workstation's %s view", (hash, title) => {
    go(hash);
    const { container } = render(<Root workstation={workstation} />);
    expect(pageOf(container)).toBeNull();
    expect(container.querySelector(".codaf-topbar-title")?.textContent).toBe(title);
  });

  it("follows hash changes between Home, Launch and the workstation", () => {
    go("");
    const { container } = render(<Root workstation={workstation} />);
    expect(pageOf(container)).toBe("home");

    navigate("#run"); // an in-page section link stays on Home
    expect(pageOf(container)).toBe("home");

    navigate("#launch");
    expect(pageOf(container)).toBe("launch");

    navigate("#workspace"); // "Open workstation"
    expect(pageOf(container)).toBeNull();
    expect(container.querySelector(".codaf-topbar-title")?.textContent).toBe("Chat");

    navigate("#home"); // the workstation's product name links back
    expect(pageOf(container)).toBe("home");
  });

  it("keeps the theme the owner picked on Home when the workstation opens", () => {
    go("");
    window.localStorage.setItem("codaf-theme", "light");
    const { container } = render(<Root workstation={workstation} />);
    act(() => screen.getByTestId("theme-toggle").click());
    expect(document.documentElement.dataset.theme).toBe("dark");
    navigate("#attention");
    expect(container.querySelector(".codaf-shell")).toBeTruthy();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeTruthy();
  });
});
