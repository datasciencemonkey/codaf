import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "./App";

// Design spec §5: the workstation gets one entry point back to Home, its product name.

describe("workstation link back to Home (#147)", () => {
  it("links the rail's mark and product name to #home and keeps it the page heading", () => {
    const { container } = render(<App initialAttention={[]} initialPreferences={[]} />);
    const link = screen.getByRole("link", { name: "PartyFact" });
    expect(link.getAttribute("href")).toBe("#home");
    expect(container.querySelector(".codaf-rail")!.contains(link)).toBe(true);
    expect(link.querySelector("h1")?.textContent).toBe("PartyFact");
    expect(screen.getByRole("heading", { name: "PartyFact" })).toBeTruthy();
    // The PartyFact mark (shared with Home's top bar) replaces the old "CF" chip
    expect(link.querySelector("svg.codaf-mark")?.getAttribute("aria-hidden")).toBe("true");
    expect(link.textContent).toBe("PartyFact");
  });
});
