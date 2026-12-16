/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";

// jsdom has no layout engine, so these guard the stylesheet itself. The real-browser layout
// checks (nothing spills out of a card, no sideways page scroll) live in
// tests/test_e2e_playwright_cuj.py.

const sources = import.meta.glob(["./**/*.tsx", "!./**/*.test.tsx"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

/** Declarations of the first top-level rule whose selector list is exactly `selector`. */
function declarations(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|\\n)${escaped}\\s*\\{([^}]*)\\}`).exec(css);
  if (!match) throw new Error(`No rule for ${selector}`);
  return match[1];
}

function selectors(): string[] {
  return [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{/g)].map((m) => m[1].trim());
}

describe("styles.css", () => {
  it("styles every codaf-* class the components render", () => {
    // localStorage keys share the prefix but are not class names
    const storageKeys = new Set(["codaf-theme", "codaf-sidebar-collapsed", "codaf-active-conversation"]);
    const defined = new Set(css.match(/\.codaf-[a-z0-9-]+/g)?.map((c) => c.slice(1)));
    const missing = new Set<string>();
    for (const [file, src] of Object.entries(sources)) {
      for (const cls of src.match(/\bcodaf-[a-z0-9-]+/g) ?? []) {
        if (!storageKeys.has(cls) && !defined.has(cls)) missing.add(`${cls} (${file})`);
      }
    }
    // `.codaf-code-pre` and `.codaf-rail-status-details` shipped unstyled in PR #93: the run
    // report pushed the Factories page 470px past the viewport and the rail pills lost their gap
    expect([...missing]).toEqual([]);
  });

  it("keeps History titles inside their card instead of centring them past both edges", () => {
    const item = declarations(".codaf-history-item");
    expect(item).toMatch(/align-items:\s*stretch/);
    expect(item).toMatch(/min-width:\s*0/);
    expect(item).toMatch(/overflow:\s*hidden/);
    const title = declarations(".codaf-history-title,\n.codaf-history-meta");
    expect(title).toMatch(/text-overflow:\s*ellipsis/);
    expect(title).toMatch(/white-space:\s*nowrap/);
  });

  it("lets selected states out-rank the global button:hover:not(:disabled) rule", () => {
    const all = selectors().join("\n");
    // `button:hover:not(:disabled)` is (0,2,1); `.x.is-active` alone is (0,2,0) and loses on hover
    for (const state of [
      ".codaf-history-item.is-active:hover:not(:disabled)",
      ".codaf-filter-chip.is-active:hover:not(:disabled)",
      ".codaf-nav-btn.is-active:hover:not(:disabled)",
      ".codaf-palette-item.is-selected:hover:not(:disabled)",
      ".codaf-tab-chip.is-selected > button:hover:not(:disabled)",
    ]) {
      expect(all).toContain(state);
    }
  });

  it("only gives Metric and Progress a flex-basis inside a Row", () => {
    // In a Card body (a column) `flex: 1 1 200px` is a 200px *height*: a blank gap under the bar
    expect(declarations(".codaf-metric")).toMatch(/flex:\s*0 0 auto/);
    expect(declarations(".codaf-progress")).toMatch(/flex:\s*0 0 auto/);
    expect(declarations(".codaf-a2ui-row > .codaf-metric")).toMatch(/flex:\s*1 1 140px/);
    expect(declarations(".codaf-a2ui-row > .codaf-progress")).toMatch(/flex:\s*1 1 200px/);
  });

  it("keeps the inline run transcript a fixed-height recess that lands below the top bar", () => {
    // A fixed height means streamed lines never push the page around under the reader (#101)
    const log = declarations(".codaf-run-transcript-log");
    expect(log).toMatch(/height:\s*clamp\(/);
    expect(log).toMatch(/overflow:\s*auto/);
    // ...including the "Connecting…" placeholder: Inspect Stream scrolls while it is showing, and
    // real Chrome caught the card growing ~300px past the fold once the first events arrived
    const height = /height:\s*(clamp\([^;]+\))/;
    expect(declarations(".codaf-run-transcript-empty").match(height)?.[1]).toBe(log.match(height)?.[1]);
    expect(declarations(".codaf-run-transcript-row")).toMatch(/overflow-wrap:\s*anywhere/);
    // Inspect Stream scrolls the card in; without a margin the sticky top bar would cover it
    expect(declarations(".codaf-run-card")).toMatch(/scroll-margin-top:\s*\d+px/);
    expect(declarations(".codaf-run-reason-text")).toMatch(/white-space:\s*pre-wrap/);
  });

  it("caps the chat composer's factory picker so long factory names cannot squeeze the prompt", () => {
    expect(declarations(".codaf-chat-composer .codaf-select-inline")).toMatch(/max-width:\s*200px/);
    expect(declarations(".codaf-chat-composer.codaf-input-row")).toMatch(/flex-wrap:\s*nowrap/);
  });
});
