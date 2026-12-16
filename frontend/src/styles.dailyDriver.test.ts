/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";

// Issue #108. jsdom has no layout engine, so these guard the stylesheet; the real-Chrome checks
// (no palette row spills, runs above the fold) live in tests/test_e2e_playwright_cuj.py.

function declarations(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|\\n)${escaped}\\s*\\{([^}]*)\\}`).exec(css);
  if (!match) throw new Error(`No rule for ${selector}`);
  return match[1];
}

function selectors(): string[] {
  return [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{/g)].map((m) => m[1].trim());
}

describe("daily-driver styles (#108)", () => {
  it("ellipsizes long palette commands inside their row", () => {
    // "Open thread: <title>" and "Sync GitHub Issues: <factory>" carry user text of any length.
    // Palette rows are buttons (inline-flex), so the label must be allowed to shrink.
    const label = declarations(".codaf-palette-label");
    expect(label).toMatch(/flex:\s*1 1 auto/);
    expect(label).toMatch(/min-width:\s*0/);
    const text = declarations(".codaf-palette-text");
    expect(text).toMatch(/min-width:\s*0/);
    expect(text).toMatch(/overflow:\s*hidden/);
    expect(text).toMatch(/text-overflow:\s*ellipsis/);
    expect(text).toMatch(/white-space:\s*nowrap/);
    const hint = declarations(".codaf-palette-hint");
    expect(hint).toMatch(/flex-shrink:\s*0/);
    expect(hint).toMatch(/white-space:\s*nowrap/);
  });

  it("gives every palette group badge one width so labels start in one column", () => {
    // "View", "Action", "Thread" and "Factory" differ in length; a min-width let the longer ones
    // push their label right
    const group = declarations(".codaf-palette-group");
    expect(group).toMatch(/flex:\s*0 0 \d+px/);
    expect(group).not.toMatch(/min-width/);
  });

  it("keeps the open Register a factory disclosure tinted under the pointer", () => {
    // `button:hover:not(:disabled)` is (0,2,1) and would drop the open tint on hover
    expect(selectors().join("\n")).toContain(
      '.codaf-register-toggle[aria-expanded="true"]:hover:not(:disabled)'
    );
  });
});
