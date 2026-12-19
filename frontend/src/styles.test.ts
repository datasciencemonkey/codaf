/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";
import homeCss from "./home/home.css?raw";

// jsdom has no layout engine, so these guard the stylesheet itself. The real-browser layout
// checks (nothing spills out of a card, no sideways page scroll) live in
// tests/test_e2e_playwright_cuj.py.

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

  it("wraps unbroken tokens in Attention summaries instead of scrolling the page sideways", () => {
    // A failed run's summary carried a 100-char pytest node id and pushed the 1024px page 46px wide
    expect(declarations(".codaf-item-summary")).toMatch(/overflow-wrap:\s*anywhere/);
    expect(declarations(".codaf-item-summary")).toMatch(/min-width:\s*0/);
  });

  it("caps the chat composer's factory picker so long factory names cannot squeeze the prompt", () => {
    expect(declarations(".codaf-chat-composer .codaf-select-inline")).toMatch(/max-width:\s*200px/);
    expect(declarations(".codaf-chat-composer.codaf-input-row")).toMatch(/flex-wrap:\s*nowrap/);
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

  it("keeps a judge block (solid amber) apart from a flag that let the output through (outline)", () => {
    const rr = componentCss["./runs/runResults.styles.css"];
    const rule = (sel: string) =>
      new RegExp(`(?:^|\\n)${sel.replace(/\./g, "\\.")}\\s*\\{([^}]*)\\}`).exec(rr)?.[1] ?? "";
    expect(rule(".codaf-rr-judge.is-blocked")).toMatch(/--rr-judge-tint:\s*var\(--warn-fill\)/);
    expect(rule(".codaf-rr-judge")).toMatch(/--rr-judge-tint:\s*var\(--warn-tint\)/);
    expect(rule(".codaf-rr-pill")).toMatch(/background:\s*var\(--rr-judge-tint\)/);
  });
});
