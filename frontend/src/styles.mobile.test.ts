/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";

describe("Mobile navigation CSS rules", () => {
  it("hides the mobile nav trigger on desktop and turns the rail into a fixed slide-over drawer at <=860px", () => {
    expect(css).toMatch(/\.codaf-mobile-nav-btn[\s\S]*?display:\s*none/);
    expect(css).toMatch(/\.codaf-mobile-scrim\s*\{[^}]*display:\s*none/);
    expect(css).toMatch(/@media\s*\(max-width:\s*860px\)[\s\S]*?\.codaf-rail\.is-mobile-open/);
  });
});
