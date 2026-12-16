import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "./App";

describe("Mobile navigation drawer", () => {
  it("toggles the mobile drawer from the topbar menu button and closes on tab switch or Escape", () => {
    render(<App initialAttention={[]} />);

    const toggle = screen.getByTestId("mobile-nav-toggle");
    const rail = document.querySelector(".codaf-rail");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(rail?.classList.contains("is-mobile-open")).toBe(false);

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(rail?.classList.contains("is-mobile-open")).toBe(true);

    // Selecting a navigation tab closes the mobile drawer
    fireEvent.click(screen.getByRole("button", { name: /^Chat$/i }));
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(rail?.classList.contains("is-mobile-open")).toBe(false);

    // Reopen and close with Escape
    fireEvent.click(toggle);
    expect(rail?.classList.contains("is-mobile-open")).toBe(true);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(rail?.classList.contains("is-mobile-open")).toBe(false);
  });
});
