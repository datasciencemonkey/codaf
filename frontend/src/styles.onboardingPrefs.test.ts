/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";

// Issue #114. jsdom has no layout engine, so these guard the stylesheet; the real-Chrome checks
// (no chip or preference card spills, no sideways page scroll at 1440/1024/390px) were run
// against the live server (see project-knowhow/chat-starters-and-preferences-ux.md).

function declarations(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|\\n)${escaped}\\s*\\{([^}]*)\\}`).exec(css);
  if (!match) throw new Error(`No rule for ${selector}`);
  return match[1];
}

function selectors(): string[] {
  return [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{/g)].map((m) => m[1].trim());
}

/** Declarations for `selector` inside any `@media (max-width: <px>px)` block. */
function mediaDeclarations(px: number, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const rule = new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`);
  for (const start of css.matchAll(new RegExp(`@media \\(max-width: ${px}px\\)\\s*\\{`, "g"))) {
    // Walk to the brace that closes this media block
    let depth = 1;
    let i = start.index + start[0].length;
    while (depth > 0 && i < css.length) {
      if (css[i] === "{") depth += 1;
      if (css[i] === "}") depth -= 1;
      i += 1;
    }
    const match = rule.exec(css.slice(start.index + start[0].length, i - 1));
    if (match) return match[1];
  }
  throw new Error(`No ${px}px media rule for ${selector}`);
}

describe("chat starter chips (#114)", () => {
  it("wraps the chip row instead of pushing a 390px phone sideways", () => {
    const list = declarations(".codaf-starter-list");
    expect(list).toMatch(/list-style:\s*none/);
    expect(list).toMatch(/flex-wrap:\s*wrap/);
    expect(list).toMatch(/min-width:\s*0/);
  });

  it("lets a long starter wrap inside its chip instead of overflowing it", () => {
    // Chips are <button>s: the global rule makes them inline-flex, so the text must be allowed
    // to wrap and the chip capped at its row
    const chip = declarations(".codaf-starter-chip");
    expect(chip).toMatch(/white-space:\s*normal/);
    expect(chip).toMatch(/overflow-wrap:\s*anywhere/);
    expect(chip).toMatch(/max-width:\s*100%/);
    expect(chip).toMatch(/text-align:\s*left/);
    const minHeight = /min-height:\s*(\d+)px/.exec(chip);
    expect(Number(minHeight?.[1])).toBeGreaterThanOrEqual(36);
  });

  it("keeps the chip hover tint above the global button:hover:not(:disabled) rule", () => {
    expect(selectors().join("\n")).toContain(".codaf-starter-chip:hover:not(:disabled)");
  });

  it("gives phones full-width chips with 44px touch targets", () => {
    const phone = mediaDeclarations(640, ".codaf-starter-chip");
    expect(phone).toMatch(/min-height:\s*44px/);
    expect(phone).toMatch(/width:\s*100%/);
  });
});

describe("first answer on a phone (#114)", () => {
  it("breaks a bare URL in an answer instead of spilling it out of the 390px card", () => {
    // Real-Chrome QA: a tapped Ask Genie starter answered with a bare GitHub URL that ran
    // past the Chat card on a 390px iPhone
    expect(declarations(".codaf-md-link")).toMatch(/overflow-wrap:\s*anywhere/);
  });
});

describe("learned preference cards (#114)", () => {
  it("lets the value columns shrink below an unbroken token's width", () => {
    // `1fr` keeps a min-content floor, so a long unbroken value widened the whole card
    expect(declarations(".codaf-pref-grid")).toMatch(
      /grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/
    );
    expect(declarations(".codaf-pref-box")).toMatch(/min-width:\s*0/);
  });

  it("wraps long keys, values and raw signals anywhere instead of overflowing", () => {
    for (const selector of [".codaf-pref-key", ".codaf-pref-value", ".codaf-pref-signal"]) {
      const rule = declarations(selector);
      expect(rule, selector).toMatch(/overflow-wrap:\s*anywhere/);
      expect(rule, selector).toMatch(/min-width:\s*0/);
    }
    // The verbatim value keeps the owner's line breaks
    expect(declarations(".codaf-pref-value")).toMatch(/white-space:\s*pre-wrap/);
  });

  it("wraps the badge row and lets a long factory scope ellipsize inside the card", () => {
    expect(declarations(".codaf-pref-badges")).toMatch(/flex-wrap:\s*wrap/);
    const pill = declarations(".codaf-pref-badges > .codaf-pill");
    expect(pill).toMatch(/min-width:\s*0/);
    expect(pill).toMatch(/max-width:\s*100%/);
    // Real-Chrome QA: `text-overflow` skips an inline-flex pill's anonymous text, so the long
    // scope was hard-clipped with no ellipsis. A block pill ellipsizes it.
    expect(pill).toMatch(/display:\s*block/);
  });

  it("stacks the key above its badges so action buttons keep their row", () => {
    const head = declarations(".codaf-pref-head");
    expect(head).toMatch(/flex-direction:\s*column/);
    expect(head).toMatch(/align-items:\s*flex-start/);
  });
});
