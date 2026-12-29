/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./styles.css?raw";
import floorCss from "./floor/floor.css?raw";
import detectorCss from "./cell/eventDisplay/eventDisplay.styles.css?raw";

// The one stylesheet test file. jsdom has no layout engine, so these guard the stylesheets
// themselves. The real-browser layout checks (nothing spills out of the Floor, no sideways page
// scroll) live in tests/test_e2e_floor_cuj.py.

const sources = import.meta.glob(["./**/*.tsx", "!./**/*.test.tsx"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

// Self-contained component stylesheets count as styled (#138). Name them `*.styles.css`:
// vite.config css.include keeps real CSS only for ?raw reads matching /styles\.css/ (and floor.css),
// so others read as empty.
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

/** The classes with more than one rule: at the top, or within one media query. Also those that share a rule. */
function repeated(sheet: string): { count: number; twice: string[] } {
  const seen = new Map<string, number>();
  const open: string[] = [];
  for (const [, words, mark] of sheet.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{};]*)([{};])/g)) {
    if (mark === "}") open.pop();
    if (mark !== "{") continue;
    for (const one of words.split(",").map((w) => w.trim())) {
      if (!/^\.fp-[a-z0-9-]+$/.test(one)) continue;
      const name = [...open, one].join(" ");
      seen.set(name, (seen.get(name) ?? 0) + 1);
    }
    open.push(words.trim().replace(/\s+/g, " "));
  }
  return { count: seen.size, twice: [...seen].filter(([, n]) => n > 1).map(([name]) => name) };
}

describe("styles.css", () => {
  it("styles every codaf-* class the components render", () => {
    // localStorage keys share the prefix but are not class names
    const storageKeys = new Set(["codaf-theme"]);
    const allCss = [css, ...Object.values(componentCss)].join("\n");
    const defined = new Set(allCss.match(/\.codaf-[a-z0-9-]+/g)?.map((c) => c.slice(1)));
    const missing = new Set<string>();
    for (const [file, src] of Object.entries(sources)) {
      for (const cls of src.match(/\bcodaf-[a-z0-9-]+/g) ?? []) {
        if (!storageKeys.has(cls) && !defined.has(cls)) missing.add(`${cls} (${file})`);
      }
    }
    // `.codaf-code-pre` shipped unstyled in PR #93 and pushed its page 470px past the viewport
    expect([...missing]).toEqual([]);
  });

  it("defines no codaf-* class that nothing renders (S9 retired the workstation's, #249)", () => {
    const rendered = Object.values(sources).join("\n");
    const unused = [...new Set(css.match(/\.codaf-[a-z0-9-]+/g))].filter((c) => !rendered.includes(c.slice(1)));
    expect(unused).toEqual([]);
  });

  it("lets selected, open and tinted states out-rank the global button:hover:not(:disabled) rule", () => {
    const all = selectors().join("\n");
    // `button:hover:not(:disabled)` is (0,2,1); `.x.is-active` alone is (0,2,0) and loses on hover
    for (const state of [
      ".codaf-palette-item.is-selected:hover:not(:disabled)",
      ".codaf-tab-chip.is-selected > button:hover:not(:disabled)",
    ]) {
      expect(all).toContain(state);
    }
  });

  it("wraps an unbroken link anywhere instead of spilling it out of its card", () => {
    // A bare GitHub URL in a Genie answer ran past the 390px card (#114)
    expect(declarations(".codaf-md-link")).toMatch(/overflow-wrap:\s*anywhere/);
  });

  it("ellipsizes a palette command inside its row", () => {
    // "Show runs for <repo>" carries text of any length. Palette rows are buttons (inline-flex),
    // so the label must be allowed to shrink.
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

});

// #161: the app's tokens on the Databricks palette (design spec §4.1, §14)
describe("the palette (#161)", () => {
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

  // The detector's sheet scopes --pf-* to .pf-tokens, so the values are restated, never referenced
  const pf = {
    light: tokens(detectorCss, ".pf-tokens"),
    dark: tokens(detectorCss, ':root[data-theme="dark"] .pf-tokens'),
  };

  it("restates the detector's --pf-* palette on the root tokens", () => {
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

  // Floorplan spec §5.4 (#201)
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
    const floorSheets = [floorCss, ...Object.entries(componentCss).filter(([f]) => /^\.\/(floor|validation)\//.test(f)).map(([, css]) => css)];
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

  it("gives each class of the validation screens one rule, so that a new thing cannot take the class of an old one", () => {
    // A frame got the class of the whole page: the page was white in the dark theme and as high as the frame (#450)
    const sheets = Object.entries(componentCss).filter(([f]) => f.startsWith("./validation/")).map(([, sheet]) => sheet);
    expect(repeated(sheets.join("\n")).count).toBeGreaterThan(150);
    // One rule of its own and one that it shares, since before this test, for the same thing. The list only shrinks
    const before = ["checks", "check-body", "error", "evidence", "evidence-list", "field", "form", "soon", "stale", "tasks"];
    expect(repeated(sheets.join("\n")).twice.sort()).toEqual(before.map((c) => `.fp-val-${c}`).sort());
  });

  it("sees a repeated class in a group, wherever it stands, and in one media query", () => {
    const twice = (sheet: string) => repeated(sheet).twice;
    expect(twice(".fp-a {}\n.fp-b,\n.fp-a {}")).toEqual([".fp-a"]);
    expect(twice(".fp-a,\n.fp-b {}\n.fp-a {}")).toEqual([".fp-a"]);
    expect(twice("@media (width < 9px) {\n  .fp-a {}\n  .fp-b, .fp-a {}\n}")).toEqual(["@media (width < 9px) .fp-a"]);
    // The same thing at another size, or in another place, is no second rule
    expect(twice(".fp-a { color: red; }\n@media (width < 9px) { .fp-a {} }\n.fp-b .fp-a {}\n.fp-a:hover {}\n/* .fp-a {} */")).toEqual([]);
  });

  it("puts no relative selector inside :is(), :where() or :not(), where the browser drops it unseen", () => {
    // `.x :is(.a, > .b)` matched only `.a`: a focused shipped run's mark landed in a stray grid cell (#260)
    const all = { "./styles.css": css, "./floor/floor.css": floorCss, ...componentCss };
    const found = Object.entries(all).flatMap(([file, text]) =>
      [...text.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/:(?:is|where|not)\(([^)]*)\)/g)]
        .filter((m) => m[1].split(",").some((part) => /^\s*[>+~]/.test(part)))
        .map((m) => `${file}: ${m[0]}`)
    );
    expect(found).toEqual([]);
  });
});

// Every stylesheet under src/, imported the way a component imports it (not ?raw).
const importedSheets = import.meta.glob("./**/*.css", { eager: true });

describe("stylesheets in jsdom (#327)", () => {
  it("gives jsdom no rules: a sheet a component imports stays blank in tests", () => {
    // jsdom's selector engine (nwsapi) caches 1,000 compiled selectors. Past that, every
    // getComputedStyle (each getByRole) recompiles them all: with src/'s ~1,200 injected, the
    // Floor and Archive tests went from under 2 s each to about 20 s and timed out.
    // vite.config.ts css.include keeps real CSS only for the ?raw reads above (and the @font-face
    // files, which hold no selectors), so a new selector never slows a test down.
    expect(Object.keys(importedSheets).length).toBeGreaterThan(10);
    const rules = [...document.styleSheets].flatMap((sheet) => [...sheet.cssRules]);
    expect(rules.length, "a component's stylesheet reached jsdom: see vite.config.ts css.include").toBe(0);
  });
});
