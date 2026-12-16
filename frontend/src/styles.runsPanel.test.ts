/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";

function declarations(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|\\n)${escaped}\\s*\\{([^}]*)\\}`).exec(css);
  if (!match) throw new Error(`No rule for ${selector}`);
  return match[1];
}

describe("RunsPanel styles", () => {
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
});
