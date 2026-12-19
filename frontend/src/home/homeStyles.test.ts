/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import css from "./home.css?raw";

// jsdom has no layout engine, so these guard the stylesheet itself. Real-browser layout checks
// for Home and Launch live in tests/test_e2e_home_shell_147.py.

const sources = import.meta.glob(["../**/*.tsx", "!../**/*.test.tsx"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const bare = css.replace(/\/\*[\s\S]*?\*\//g, "");
// Keyframe steps (`to`, `50%`) are not selectors; drop the blocks before scanning selectors
const rulesOnly = bare.replace(/@keyframes[^{]*\{(?:[^{}]*\{[^}]*\})*\s*\}/g, "");

/** Declarations of the rule whose selector list is exactly `selector`. */
function declarations(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|\\n|\\})\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(bare);
  if (!match) throw new Error(`No rule for ${selector}`);
  return match[1];
}

function tokens(selector: string): Record<string, string> {
  return Object.fromEntries(
    [...declarations(selector).matchAll(/(--pf-[a-z0-9-]+)\s*:\s*([^;]+);/g)].map((m) => [
      m[1],
      m[2].trim(),
    ])
  );
}

// Design spec §4.1: [token, dark, light]
const COLOUR_TOKENS: [string, string, string][] = [
  ["--pf-ground", "#0B2026", "#F9F7F4"],
  ["--pf-panel", "#11292F", "#FFFFFF"],
  ["--pf-fill", "#1B3139", "#EEEDE9"],
  ["--pf-ink", "#F9F7F4", "#0B2026"],
  ["--pf-ink-2", "#C2CCD0", "#303F47"],
  ["--pf-ink-3", "#8FA3AB", "#5A6F77"],
  ["--pf-ring", "#3A535D", "#BCC6CA"],
  ["--pf-ring-strong", "#7C959D", "#6B8088"],
  ["--pf-lava", "#FF3621", "#FF3621"],
  ["--pf-on-lava", "#0B2026", "#0B2026"],
  ["--pf-claude", "#00A972", "#00875C"],
  ["--pf-codex", "#4BA3E3", "#2272B4"],
  ["--pf-deposit", "#FFAB00", "#A86B00"],
  ["--pf-deposit-ink", "#FFAB00", "#8A5800"],
  ["--pf-hit", "#F9F7F4", "#0B2026"],
  ["--pf-rule", "rgba(124, 149, 157, 0.3)", "rgba(107, 128, 136, 0.34)"],
];

// .pf-tokens lends the same tokens, and nothing else, to the workstation's live event (#169)
const LIGHT = ".pf-page,\n.pf-tokens";
const DARK = ':root[data-theme="dark"] .pf-page,\n:root[data-theme="dark"] .pf-tokens';

describe("home.css tokens", () => {
  it("defines every §4.1 colour token for light (default) and dark", () => {
    const light = tokens(LIGHT);
    const dark = tokens(DARK);
    for (const [name, darkValue, lightValue] of COLOUR_TOKENS) {
      expect(light[name], `${name} light`).toBe(lightValue);
      expect(dark[name], `${name} dark`).toBe(darkValue);
    }
  });

  it("only re-declares colours in the dark theme", () => {
    expect(Object.keys(tokens(DARK)).sort()).toEqual(COLOUR_TOKENS.map(([n]) => n).sort());
  });

  it("defines the shared type, shape, space and motion tokens", () => {
    const light = tokens(LIGHT);
    expect(light["--pf-sans"]).toMatch(/^"DM Sans"/);
    expect(light["--pf-mono"]).toMatch(/^"DM Mono"/);
    expect(light["--pf-radius"]).toBe("3px");
    expect(light["--pf-pad"]).toBe("clamp(20px, 3.9vw, 56px)");
    expect(light["--pf-section-pad"]).toBe("clamp(72px, 9vw, 128px)");
    expect(light["--pf-bar-height"]).toBe("68px");
    expect(light["--pf-beat"]).toBe("70ms");
    expect(light["--pf-ease"]).toBe("cubic-bezier(0.16, 1, 0.3, 1)");
  });

  it("keeps the tokens scoped to the Home/Launch pages and the token-only .pf-tokens", () => {
    // No --pf-* token may leak onto :root itself
    const rules = [...bare.matchAll(/([^{}]+)\{([^}]*)\}/g)].map((m) => ({
      selector: m[1].trim(),
      body: m[2],
    }));
    const declaring = rules.filter((r) => /--pf-[a-z0-9-]+\s*:/.test(r.body));
    // Design tokens live only on the two page-root rules
    const declaringDesignTokens = declaring
      .filter((r) => /--pf-(?!btn-)[a-z0-9-]+\s*:/.test(r.body))
      .map((r) => r.selector);
    expect(declaringDesignTokens.sort()).toEqual([DARK, LIGHT].sort());
    // Components may set the --pf-btn-* button variables, but only on pf-* elements
    for (const { selector } of declaring) {
      for (const part of selector.split(",")) expect(part, selector).toMatch(/\.pf-/);
    }
  });

  it("scopes every rule under a pf-* element, so nothing restyles the workstation", () => {
    // A bare `button {}` or `h1 {}` here would leak into the workstation through the bundle
    const selectorList = [...rulesOnly.matchAll(/([^{}]+)\{/g)]
      .map((m) => m[1].trim())
      .filter((sel) => !sel.startsWith("@"));
    for (const selector of selectorList) {
      for (const part of selector.split(",")) expect(part.trim(), selector).toMatch(/\.pf-/);
    }
  });

  it("reads only its own tokens, so the workstation palette never bleeds in", () => {
    const used = new Set([...bare.matchAll(/var\((--[a-z0-9-]+)/g)].map((m) => m[1]));
    expect([...used].filter((v) => !v.startsWith("--pf-"))).toEqual([]);
  });
});

describe("home.css constraints (design spec §4.3, §12)", () => {
  it("loads nothing remote and draws no shadows or gradients", () => {
    expect(bare).not.toMatch(/url\(/);
    expect(bare).not.toMatch(/@import/);
    expect(bare).not.toMatch(/gradient\(/);
    for (const m of bare.matchAll(/box-shadow\s*:\s*([^;]+);/g)) expect(m[1].trim()).toBe("none");
  });

  it("resets the workstation's global button rules under .pf-page", () => {
    // styles.css skins every <button> and its :hover / [aria-pressed] / :active states at up to
    // (0,5,1). The reset routes background, border and ink through --pf-btn-* in every state so
    // a page component restyles a button by setting those variables, at any specificity.
    const base = declarations(".pf-page :where(button)");
    expect(base).toMatch(/background:\s*var\(--pf-btn-bg, transparent\)/);
    expect(base).toMatch(/border:\s*1px solid var\(--pf-btn-border, transparent\)/);
    expect(base).toMatch(/color:\s*var\(--pf-btn-ink, inherit\)/);
    const states = declarations(
      '.pf-page button:hover:not(:disabled),\n.pf-page button[aria-pressed="true"],\n' +
        '.pf-page button[aria-pressed="true"]:hover:not(:disabled)'
    );
    expect(states).toMatch(/background:\s*var\(--pf-btn-bg, transparent\)/);
    expect(states).toMatch(/border-color:\s*var\(--pf-btn-border, transparent\)/);
    expect(states).toMatch(/color:\s*var\(--pf-btn-ink, inherit\)/);
    expect(
      declarations(
        ".pf-page button:active:not(:disabled):not(.btn-ghost):not(.codaf-nav-btn):not(.codaf-palette-item)"
      )
    ).toMatch(/box-shadow:\s*none/);
  });

  it("lets a single class colour a page link", () => {
    // `.pf-page a` is (0,1,1) and would beat `.pf-mark` / a Lava CTA link's colour (0,1,0)
    expect(bare).not.toMatch(/\.pf-page a\s*\{/);
    expect(declarations(".pf-page :where(a)")).toMatch(/color:\s*inherit/);
  });

  it("draws the 2px ink focus outline at 3px offset (§15)", () => {
    const focus = declarations(".pf-page :focus-visible");
    expect(focus).toMatch(/outline:\s*2px solid var\(--pf-ink\)/);
    expect(focus).toMatch(/outline-offset:\s*3px/);
  });

  it("styles every pf-* class a component renders", () => {
    // Copy that merely mentions a pf- name (the pf-guard hook, pf-run-<id> Sandboxes) is not a
    // class; add such words here when a page starts printing them.
    const notClasses = new Set(["pf-guard", "pf-run", "pf-spike"]);
    const defined = new Set(bare.match(/\.pf-[a-z0-9-]+/g)?.map((c) => c.slice(1)));
    const missing = new Set<string>();
    for (const [file, src] of Object.entries(sources)) {
      for (const m of src.matchAll(/(?<![\w-])pf-[a-z0-9-]*[a-z0-9]/g)) {
        if (!notClasses.has(m[0]) && !defined.has(m[0])) missing.add(`${m[0]} (${file})`);
      }
    }
    expect([...missing]).toEqual([]);
  });
});
