/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";
import floorCss from "./floor/floor.css?raw";
import homeCss from "./home/home.css?raw";

// The one stylesheet test file (it absorbed styles.{dailyDriver,mobile,onboardingPrefs,runsPanel}).
// jsdom has no layout engine, so these guard the stylesheet itself. The real-browser layout
// checks (nothing spills out of a card, no sideways page scroll) live in
// tests/test_e2e_playwright_cuj.py; #114's 1440/1024/390px pass is in
// project-knowhow/chat-starters-and-preferences-ux.md.

const sources = import.meta.glob(["./**/*.tsx", "!./**/*.test.tsx"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

// Self-contained component stylesheets count as styled (#138). Name them `*.styles.css`:
// vite.config css.include keeps only files matching /styles\.css/, so others read as empty.
const componentCss = import.meta.glob(["./**/*.css", "!./styles.css"], {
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

describe("styles.css", () => {
  it("styles every codaf-* class the components render", () => {
    // localStorage keys share the prefix but are not class names
    const storageKeys = new Set([
      "codaf-theme",
      "codaf-sidebar-collapsed",
      "codaf-active-conversation",
      "codaf-live-event",
    ]);
    const allCss = [css, ...Object.values(componentCss)].join("\n");
    const defined = new Set(allCss.match(/\.codaf-[a-z0-9-]+/g)?.map((c) => c.slice(1)));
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

  it("lets selected, open and tinted states out-rank the global button:hover:not(:disabled) rule", () => {
    const all = selectors().join("\n");
    // `button:hover:not(:disabled)` is (0,2,1); `.x.is-active` alone is (0,2,0) and loses on hover
    for (const state of [
      ".codaf-history-item.is-active:hover:not(:disabled)",
      ".codaf-filter-chip.is-active:hover:not(:disabled)",
      ".codaf-nav-btn.is-active:hover:not(:disabled)",
      ".codaf-palette-item.is-selected:hover:not(:disabled)",
      ".codaf-tab-chip.is-selected > button:hover:not(:disabled)",
      // #108: the open Register a factory disclosure keeps its tint under the pointer
      '.codaf-register-toggle[aria-expanded="true"]:hover:not(:disabled)',
      // #114: the starter chip hover tint
      ".codaf-starter-chip:hover:not(:disabled)",
    ]) {
      expect(all).toContain(state);
    }
  });

  it("wraps unbroken user text anywhere instead of spilling it out of its card", () => {
    // A failed run's summary carried a 100-char pytest node id and pushed the 1024px page 46px
    // wide; a bare GitHub URL in a Genie answer ran past the 390px Chat card (#114)
    for (const selector of [
      ".codaf-item-summary",
      ".codaf-md-link",
      ".codaf-run-transcript-row",
      ".codaf-starter-chip",
      ".codaf-pref-key",
      ".codaf-pref-value",
      ".codaf-pref-signal",
    ]) {
      expect(declarations(selector), selector).toMatch(/overflow-wrap:\s*anywhere/);
    }
    for (const selector of [".codaf-item-summary", ".codaf-pref-key", ".codaf-pref-value", ".codaf-pref-signal"]) {
      expect(declarations(selector), selector).toMatch(/min-width:\s*0/);
    }
  });

  it("ellipsizes one-line text (History titles, palette commands) inside its row", () => {
    // History titles were centred past both card edges
    const item = declarations(".codaf-history-item");
    expect(item).toMatch(/align-items:\s*stretch/);
    expect(item).toMatch(/min-width:\s*0/);
    expect(item).toMatch(/overflow:\s*hidden/);
    const title = declarations(".codaf-history-title,\n.codaf-history-meta");
    expect(title).toMatch(/text-overflow:\s*ellipsis/);
    expect(title).toMatch(/white-space:\s*nowrap/);
    // #108: "Open thread: <title>" and "Sync GitHub Issues: <factory>" carry user text of any
    // length. Palette rows are buttons (inline-flex), so the label must be allowed to shrink.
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

  it("only gives Metric and Progress a flex-basis inside a Row", () => {
    // In a Card body (a column) `flex: 1 1 200px` is a 200px *height*: a blank gap under the bar
    expect(declarations(".codaf-metric")).toMatch(/flex:\s*0 0 auto/);
    expect(declarations(".codaf-progress")).toMatch(/flex:\s*0 0 auto/);
    expect(declarations(".codaf-a2ui-row > .codaf-metric")).toMatch(/flex:\s*1 1 140px/);
    expect(declarations(".codaf-a2ui-row > .codaf-progress")).toMatch(/flex:\s*1 1 200px/);
  });

  it("caps the chat composer's factory picker so long factory names cannot squeeze the prompt", () => {
    expect(declarations(".codaf-chat-composer .codaf-select-inline")).toMatch(/max-width:\s*200px/);
    expect(declarations(".codaf-chat-composer.codaf-input-row")).toMatch(/flex-wrap:\s*nowrap/);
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
    // Inspect Stream scrolls the card in; without a margin the sticky top bar would cover it
    expect(declarations(".codaf-run-card")).toMatch(/scroll-margin-top:\s*\d+px/);
    expect(declarations(".codaf-run-reason-text")).toMatch(/white-space:\s*pre-wrap/);
  });

  it("wraps the chat starter chips on a 390px phone, with 44px full-width touch targets", () => {
    // #114
    const list = declarations(".codaf-starter-list");
    expect(list).toMatch(/list-style:\s*none/);
    expect(list).toMatch(/flex-wrap:\s*wrap/);
    expect(list).toMatch(/min-width:\s*0/);
    // Chips are <button>s: the global rule makes them inline-flex, so the text must be allowed
    // to wrap and the chip capped at its row
    const chip = declarations(".codaf-starter-chip");
    expect(chip).toMatch(/white-space:\s*normal/);
    expect(chip).toMatch(/max-width:\s*100%/);
    expect(chip).toMatch(/text-align:\s*left/);
    const minHeight = /min-height:\s*(\d+)px/.exec(chip);
    expect(Number(minHeight?.[1])).toBeGreaterThanOrEqual(36);
    const phone = mediaDeclarations(640, ".codaf-starter-chip");
    expect(phone).toMatch(/min-height:\s*44px/);
    expect(phone).toMatch(/width:\s*100%/);
  });

  it("lays out learned preference cards so long values shrink, keep line breaks and ellipsize", () => {
    // #114: `1fr` keeps a min-content floor, so a long unbroken value widened the whole card
    expect(declarations(".codaf-pref-grid")).toMatch(
      /grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/
    );
    expect(declarations(".codaf-pref-box")).toMatch(/min-width:\s*0/);
    // The verbatim value keeps the owner's line breaks
    expect(declarations(".codaf-pref-value")).toMatch(/white-space:\s*pre-wrap/);
    expect(declarations(".codaf-pref-badges")).toMatch(/flex-wrap:\s*wrap/);
    const pill = declarations(".codaf-pref-badges > .codaf-pill");
    expect(pill).toMatch(/min-width:\s*0/);
    expect(pill).toMatch(/max-width:\s*100%/);
    // Real-Chrome QA: `text-overflow` skips an inline-flex pill's anonymous text, so the long
    // scope was hard-clipped with no ellipsis. A block pill ellipsizes it.
    expect(pill).toMatch(/display:\s*block/);
    // The key sits above its badges so action buttons keep their row
    const head = declarations(".codaf-pref-head");
    expect(head).toMatch(/flex-direction:\s*column/);
    expect(head).toMatch(/align-items:\s*flex-start/);
  });

  it("hides the mobile nav trigger on desktop and turns the rail into a slide-over drawer at <=860px", () => {
    expect(css).toMatch(/\.codaf-mobile-nav-btn[\s\S]*?display:\s*none/);
    expect(css).toMatch(/\.codaf-mobile-scrim\s*\{[^}]*display:\s*none/);
    expect(css).toMatch(/@media\s*\(max-width:\s*860px\)[\s\S]*?\.codaf-rail\.is-mobile-open/);
  });
});

// #161: the workstation re-skin onto the Databricks palette (design spec §4.1, §14)
describe("workstation palette (#161)", () => {
  /** Custom properties declared in the first rule whose selector is exactly `selector`. */
  function tokens(source: string, selector: string): Record<string, string> {
    const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const body = new RegExp(`(?:^|\\n)${escaped}\\s*\\{([^}]*)\\}`).exec(source)?.[1];
    if (!body) throw new Error(`No rule for ${selector}`);
    const out: Record<string, string> = {};
    for (const m of body.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/--([a-z0-9-]+):\s*([^;]+);/g)) {
      out[m[1]] = m[2].trim().toLowerCase().replace(/\s+/g, " ");
    }
    return out;
  }

  const light = tokens(css, ":root");
  const themes = { light, dark: { ...light, ...tokens(css, ':root[data-theme="dark"]') } };

  type Rgba = [number, number, number, number];
  function rgba(value: string): Rgba {
    const hex = /^#([0-9a-f]{6})$/.exec(value);
    if (hex) return [0, 2, 4].map((i) => parseInt(hex[1].slice(i, i + 2), 16)).concat(1) as Rgba;
    const fn = /^rgba?\(([^)]+)\)$/.exec(value);
    if (!fn) throw new Error(`Not a colour: ${value}`);
    const [r, g, b, a = 1] = fn[1].split(",").map(Number);
    return [r, g, b, a];
  }
  const over = (top: Rgba, under: Rgba): Rgba =>
    [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3])).concat(1) as Rgba;
  function luminance([r, g, b]: Rgba): number {
    const lin = (v: number) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
  }
  function ratio(fg: Rgba, bg: Rgba): number {
    const [hi, lo] = [luminance(fg), luminance(bg)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  }

  it("restates the Home --pf-* palette on the workstation's own root tokens", () => {
    // home.css scopes --pf-* to .pf-page (#147), so the values are restated, never referenced
    const pf = {
      light: tokens(homeCss, ".pf-page,\n.pf-tokens"),
      dark: tokens(homeCss, ':root[data-theme="dark"] .pf-page,\n:root[data-theme="dark"] .pf-tokens'),
    };
    const mapped = {
      canvas: "ground", surface: "panel", ink: "ink", "ink-secondary": "ink-2", rule: "rule",
      "rule-strong": "ring", accent: "lava", "on-accent": "on-lava", hit: "hit",
      warn: "deposit-ink", "warn-border": "deposit",
    };
    for (const theme of ["light", "dark"] as const) {
      for (const [token, pfToken] of Object.entries(mapped)) {
        expect(themes[theme][token], `${theme} --${token}`).toBe(pf[theme][`pf-${pfToken}`].toLowerCase());
      }
    }
  });

  it("clears WCAG AA (4.5:1) for every text token on every surface it sits on, both themes", () => {
    const failures: string[] = [];
    for (const [theme, t] of Object.entries(themes)) {
      const base = ["canvas", "rail", "surface", "surface-subtle", "control"].map(
        (name) => [name, rgba(t[name])] as const
      );
      const check = (fg: string, bgName: string, bg: Rgba) => {
        const r = ratio(rgba(t[fg]), bg);
        if (r < 4.5) failures.push(`${theme} --${fg} on ${bgName}: ${r.toFixed(2)}`);
      };
      for (const fg of ["ink", "ink-secondary", "ink-muted", "accent-ink", "ok", "warn", "err", "info"]) {
        for (const [name, bg] of base) check(fg, name, bg);
      }
      // Toned text on its own tint, over every surface
      for (const [fg, tint] of [["accent-ink", "accent-tint"], ["ok", "ok-tint"], ["warn", "warn-tint"],
        ["err", "err-tint"], ["info", "info-tint"],
        // Labels and meta text sit on every toned card too
        ...["accent-tint", "ok-tint", "warn-tint", "err-tint", "info-tint"].map((tint) => ["ink-muted", tint])]) {
        for (const [name, bg] of base) check(fg, `${tint} on ${name}`, over(rgba(t[tint]), bg));
      }
      // Text on fills: Navy on Lava (and its hover), the landed block, the solid amber block
      for (const [fg, fill] of [["on-accent", "accent"], ["on-accent", "accent-hover"], ["on-hit", "hit"],
        ["on-warn", "warn-fill"]]) {
        check(fg, fill, rgba(t[fill]));
      }
    }
    expect(failures).toEqual([]);
  });

  it("sets figures and codes in the self-hosted DM Mono, at the weights it ships", () => {
    expect(light["font-mono"]).toMatch(/^"dm mono",/);
    // main.tsx imports DM Mono 400 and 500 only: anything heavier is a synthesised bold
    const heavy: string[] = [];
    for (const [file, src] of Object.entries({ "./styles.css": css, ...componentCss })) {
      for (const m of src.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^}]*)\}/g)) {
        const weight = /font-weight:\s*(\d+)/.exec(m[2]);
        if (m[2].includes("var(--font-mono)") && weight && Number(weight[1]) > 500) {
          heavy.push(`${file} ${m[1].trim()}`);
        }
      }
    }
    expect(heavy).toEqual([]);
  });

  it("draws run pills in the event display encoding: landed solid, stopped amber, drafted dashed", () => {
    expect(declarations(".codaf-pill.is-landed")).toMatch(/background:\s*var\(--hit\)/);
    expect(declarations(".codaf-pill.is-warn,\n.codaf-pill.is-stopped")).toMatch(/border-color:\s*var\(--warn-border\)/);
    expect(declarations(".codaf-pill.is-drafted")).toMatch(/border-style:\s*dashed/);
  });

  // Floorplan spec §5.4 (#201): additive tokens; nothing existing changes before S9
  it("adds the Floorplan timing, spacing and layout tokens, the same in both themes", () => {
    expect(light).toMatchObject({
      beat: "70ms", "dur-1": "140ms", "dur-2": "280ms", "dur-3": "420ms", "dur-4": "700ms",
      "ease-snap": "cubic-bezier(0.34, 1.4, 0.64, 1)",
      "space-1": "4px", "space-2": "8px", "space-3": "12px", "space-4": "16px",
      "space-5": "24px", "space-6": "32px", "space-7": "48px", "space-8": "72px",
      radius: "3px", "radius-lg": "6px", "bar-h": "56px", "floor-w": "720px",
      "agent-w-dock": "400px", "agent-w-wide": "min(760px, 60vw)", "agent-rail": "88px",
      "glass-blur": "20px", turn: "var(--accent)", "focus-ring": "2px solid var(--ink)",
    });
    const darkOnly = tokens(css, ':root[data-theme="dark"]');
    expect(Object.keys(darkOnly).filter((k) => k in light && /^(beat|dur-|space-|radius|bar-|floor-|agent-w|agent-rail|glass-|ease-)/.test(k))).toEqual([]);
  });

  it("draws the agents and the stop mark in the event display's own colours", () => {
    const pf = {
      light: tokens(homeCss, ".pf-page,\n.pf-tokens"),
      dark: tokens(homeCss, ':root[data-theme="dark"] .pf-page,\n:root[data-theme="dark"] .pf-tokens'),
    };
    for (const theme of ["light", "dark"] as const) {
      for (const [token, pfToken] of [["agent-claude", "claude"], ["agent-codex", "codex"], ["stop", "deposit"]]) {
        expect(themes[theme][token], `${theme} --${token}`).toBe(pf[theme][`pf-${pfToken}`].toLowerCase());
      }
    }
  });

  it("keeps every text token at 4.5:1 on the agent panel glass over its worst-case backdrop", () => {
    // §5.3: the glass sits over the Floor, whose darkest (light) or lightest (dark) content is
    // the theme's own ink; at alpha 0.88 --ok and --accent-ink fell under 4.5:1
    const failures: string[] = [];
    for (const [theme, t] of Object.entries(themes)) {
      for (const backdrop of ["ink", "canvas"]) {
        const glass = over(rgba(t["panel-glass"]), rgba(t[backdrop]));
        for (const fg of ["ink", "ink-secondary", "ink-muted", "accent-ink", "ok", "warn", "err", "info"]) {
          const r = ratio(rgba(t[fg]), glass);
          if (r < 4.5) failures.push(`${theme} --${fg} on glass over --${backdrop}: ${r.toFixed(2)}`);
        }
      }
    }
    expect(failures).toEqual([]);
  });

  it("styles every fp-* class the Floor renders, in floor.css or a slice's floor/*.styles.css", () => {
    const floorSheets = [floorCss, ...Object.entries(componentCss).filter(([f]) => f.startsWith("./floor/")).map(([, css]) => css)];
    const defined = new Set(floorSheets.join("\n").match(/\.fp-[a-z0-9-]+/g)?.map((c) => c.slice(1)));
    const missing = new Set<string>();
    for (const [file, src] of Object.entries(sources)) {
      for (const cls of src.match(/\bfp-[a-z0-9-]+/g) ?? []) {
        if (!defined.has(cls)) missing.add(`${cls} (${file})`);
      }
    }
    expect(defined.size).toBeGreaterThan(10);
    expect([...missing]).toEqual([]);
  });

  it("keeps a judge block (solid amber) apart from a flag that let the output through (outline)", () => {
    const rr = componentCss["./runs/runResults.styles.css"];
    const rule = (sel: string) =>
      new RegExp(`(?:^|\\n)${sel.replace(/\./g, "\\.")}\\s*\\{([^}]*)\\}`).exec(rr)?.[1] ?? "";
    expect(rule(".codaf-rr-judge.is-blocked")).toMatch(/--rr-judge-tint:\s*var\(--warn-fill\)/);
    expect(rule(".codaf-rr-judge")).toMatch(/--rr-judge-tint:\s*var\(--warn-tint\)/);
    expect(rule(".codaf-rr-pill")).toMatch(/background:\s*var\(--rr-judge-tint\)/);
    // Ink is a variable, so a flag nested in a blocked Attention Queue card keeps its amber (#175)
    expect(rule(".codaf-rr-judge.is-blocked")).toMatch(/--rr-judge-pill-ink:\s*var\(--on-warn\)/);
    expect(rule(".codaf-rr-pill")).toMatch(/color:\s*var\(--rr-judge-pill-ink\)/);
  });
});
