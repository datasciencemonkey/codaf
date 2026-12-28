import ts from "typescript";
import { describe, expect, it } from "vitest";
import pkg from "../package.json";

// #394: the validation screens and the developer screens are separate parts over a shared core.
// Both may import core. Core imports neither, and they never import each other. The backend half
// of the rule is tests/test_module_boundary.py.

type Pair = string; // "<importer> -> <imported>", paths under src/

// Vite reads every source file as text (vite.config.ts `test.css` keeps `?raw` sheets unblanked)
const TEXT = import.meta.glob<string>("./**/*.{ts,tsx,css}", { query: "?raw", import: "default", eager: true });
const SOURCES: Record<string, string> = Object.fromEntries(
  Object.entries(TEXT)
    .filter(([path]) => !/\.test\.tsx?$|\/testSetup\.ts$/.test(path) && !path.startsWith("./api/fake/"))
    .map(([path, text]) => [path.slice(2), text])
);

/** The folders and files of each part. Anything on no list is core. */
const VALIDATION = ["validation/"];
const DEVELOPER = [
  "cell/",
  "floor/",
  "runs/",
  "terminal/",
  "motion/floorMotion.ts",
  "hooks/useAttentionNotifications.ts",
  "hooks/useAttentionTitle.ts",
  "state/approvalDecisions.ts",
  "state/useApprovals.ts",
  "state/useFloorStatsView.ts",
  "state/useRunTerminal.ts",
  "state/useRunsView.ts",
  "state/useTerminal.ts",
];
/** In `floor/` but shared: the frame, the agent panel and sheet, Connections (`/api/connections` is core too), and Home's grid and sheet, which the validation home is drawn on. */
const CORE_IN_FLOOR = [
  "floor/AgentComposer.tsx",
  "floor/AgentMenu.tsx",
  "floor/AgentPanel.tsx",
  "floor/AgentSheet.tsx",
  "floor/AgentText.tsx",
  "floor/ConfirmButton.tsx",
  "floor/ConnectionsPopover.tsx",
  "floor/DeviceCodeCard.tsx",
  "floor/EarlierConversations.tsx",
  "floor/FloorRoot.tsx",
  "floor/FloorShell.tsx",
  "floor/InteractiveGrid.tsx",
  "floor/LearnedList.tsx",
  "floor/NewConversation.tsx",
  "floor/Overlay.tsx",
  "floor/RestartNotice.tsx",
  "floor/Section.tsx",
  "floor/SkillList.tsx",
  "floor/StateMark.tsx",
  "floor/TopBar.tsx",
  "floor/TurnList.tsx",
  "floor/agent.styles.css",
  "floor/agentHandoff.ts",
  "floor/agentPanel.styles.css",
  "floor/agentPanelModel.ts",
  "floor/agentSheetText.ts",
  "floor/approvalText.ts",
  "floor/composerSpot.ts",
  "floor/connections.styles.css",
  "floor/connectionsText.ts",
  "floor/developerPart.tsx",
  "floor/firstRunMemory.ts",
  "floor/lazyPart.ts",
  "floor/conversation.styles.css",
  "floor/earlier.styles.css",
  "floor/floor.css",
  "floor/floorRoute.ts",
  "floor/home.styles.css",
  "floor/homeGrid.ts",
  "floor/restart.styles.css",
  "floor/runState.ts",
  "floor/theme.ts",
  "floor/turn.styles.css",
  "floor/useComposerSpot.ts",
  "floor/useFloorRoute.ts",
];

function partOf(path: string): "core" | "developer" | "validation" {
  if (CORE_IN_FLOOR.includes(path)) return "core";
  if (VALIDATION.some((p) => path.startsWith(p))) return "validation";
  return DEVELOPER.some((p) => path.startsWith(p)) ? "developer" : "core";
}

/** Exceptions. There are none left (#394): never add one. */
const ALLOWED: readonly Pair[] = [];
/** The one file that may import both parts: it decides which of them loads. Only core imports it. */
const CHOOSES_THE_PARTS = "editions.ts";
/** How to fix a failure. */
const HELP =
  "forbidden: move the shared piece to core, or list the new file in DEVELOPER, VALIDATION or CORE_IN_FLOOR " +
  "if it belongs there; never add to ALLOWED. stale: delete the entry from ALLOWED.";

/**
 * The source files `importer` names. Any quoted path (relative, or from `/src/`) that is a source
 * file counts, so a static, side-effect, type-only, re-exported or lazy import is found the same
 * way. A folder means its index file, and `.js` may stand for the `.ts` it is built from. In a
 * stylesheet, `@import "x.css"` and `url(x.css)` need no `./`.
 */
function importsOf(importer: string, sources: Record<string, string>): string[] {
  const found = new Set<string>();
  const text = sources[importer];
  const paths = [...text.matchAll(/["'`]((?:\.\.?|\/src)(?:\/[^"'`\s?]*)?)(?:\?[^"'`\s]*)?["'`]/g)];
  if (importer.endsWith(".css")) {
    paths.push(...text.matchAll(/(?:@import\s*(?:url\(\s*)?|url\(\s*)["']?([^"'()\s?;]+)/g));
  }
  for (const [, path] of paths) {
    const base = new URL(path, `file:///src/${importer}`).pathname.replace(/^\/src\//, "").replace(/\/$/, "");
    const file = [base, `${base}.ts`, `${base}.tsx`, base.replace(/\.jsx?$/, ".ts"), base.replace(/\.jsx?$/, ".tsx"), `${base}/index.ts`, `${base}/index.tsx`]
      .map((f) => f.replace(/^\//, ""))
      .find((f) => f in sources);
    if (file) found.add(file);
  }
  return [...found];
}

function crossings(sources: Record<string, string>): Pair[] {
  const crosses = (from: string, to: string) =>
    to === CHOOSES_THE_PARTS ? partOf(from) !== "core" : partOf(to) !== "core" && partOf(to) !== partOf(from);
  return Object.keys(sources)
    .filter((from) => from !== CHOOSES_THE_PARTS)
    .flatMap((from) =>
      importsOf(from, sources)
        .filter((to) => crosses(from, to))
        .map((to) => `${from} -> ${to}`)
    )
    .sort();
}

/** Whether a file has an `import()` whose path is put together at run time. */
function buildsAPath(file: string, text: string): boolean {
  if (!/\bimport\b[^;]*\(/.test(text)) return false;
  let found = false;
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      found ||= !node.arguments[0] || !ts.isStringLiteralLike(node.arguments[0]);
    }
    ts.forEachChild(node, visit);
  };
  const kind = file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  visit(ts.createSourceFile(file, text, ts.ScriptTarget.Latest, false, kind));
  return found;
}

/** Three ways to load a file that `importsOf` cannot follow, so no shipped file may use them. */
function untraceable(sources: Record<string, string>, packages: readonly string[]): string[] {
  const known = (name: string) => packages.some((p) => name === p || name.startsWith(`${p}/`));
  return Object.entries(sources)
    .flatMap(([file, text]) => {
      const glob = /import\.meta\.glob/.test(text) ? [`${file}: import.meta.glob`] : [];
      if (file.endsWith(".css")) return glob;
      // A bare name that is no installed package is an alias
      const built = buildsAPath(file, text) ? [`${file}: import() of a path built at run time`] : [];
      const names = ts.preProcessFile(text, true, true).importedFiles.map((f) => f.fileName);
      return [...glob, ...built, ...names.filter((n) => !/^(\.|\/src\/)/.test(n) && !known(n)).map((n) => `${file}: ${n}`)];
    })
    .sort();
}

const complaints = (found: readonly Pair[], allowed: readonly Pair[]) => ({
  forbidden: found.filter((p) => !allowed.includes(p)),
  stale: allowed.filter((p) => !found.includes(p)),
});

describe("the boundary between the validation and developer screens", () => {
  it("has no import across it", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(100);
    expect(complaints(crossings(SOURCES), ALLOWED), HELP).toEqual({ forbidden: [], stale: [] });
  });

  it("loads the developer screens with import() only, so they are a chunk a partner never asks for", () => {
    const later = (text: string) => ts.preProcessFile(text.replace(/\bimport\s*\(\s*"[^"]+"\s*\)/g, "null"), true, true).importedFiles;
    const now = later(SOURCES[CHOOSES_THE_PARTS]).map((f) => f.fileName);
    const drawn = importsOf(CHOOSES_THE_PARTS, SOURCES).filter((f) => partOf(f) === "developer");
    expect(drawn).toEqual(["floor/DeveloperView.tsx"]);
    expect(importsOf("a.ts", { ...SOURCES, "a.ts": now.map((n) => `"${n}"`).join("\n") }).filter((f) => partOf(f) === "developer")).toEqual([]);
    expect(later('import { x } from "./floor/Floor";').map((f) => f.fileName)).toEqual(["./floor/Floor"]);
  });

  it("draws no shared or validation screen with a class only a developer stylesheet has", () => {
    // Such a class looks right until the developer sheets are not on the page: a partner never has them
    const classes = (part: (file: string) => boolean, css: boolean) =>
      new Set(
        Object.entries(SOURCES)
          .filter(([f]) => f.endsWith(".css") === css && part(f))
          .flatMap(([, text]) => text.replace(/\/\*[\s\S]*?\*\/|(?<!:)\/\/.*/g, "").match(/\b(?:fp|codaf|pf)-[\w-]+/g) ?? [])
      );
    const isDeveloper = (f: string) => partOf(f) === "developer";
    const theirs = classes(isDeveloper, true);
    const shared = classes((f) => !isDeveloper(f), true);
    const missing = [...classes((f) => !isDeveloper(f), false)].filter((c) => theirs.has(c) && !shared.has(c));
    // The shell looks for the first-run composer to focus it; it does not draw it
    expect(missing).toEqual(["fp-beam-input"]);
  });

  it("ships no import.meta.glob, import alias or built import() path: none can be followed", () => {
    expect(untraceable(SOURCES, Object.keys(pkg.dependencies))).toEqual([]);
    const tree = {
      "a.ts": 'const all = import.meta.glob("./cell/*.tsx");',
      "b.ts": 'import { x } from "@/cell/LiveCell";\nimport "react/jsx-runtime";\nimport "./c";',
      "c.ts": 'import {\n  y,\n} from "#cell";\nconst z = () => import("~/cell/LiveCell");',
      "d.tsx": "const load = (n: string) => import(`./cell/${n}.tsx`);",
      "e.ts": 'const load = (n: string) => import(/* @vite-ignore */ "./cell/" + n + ".tsx");',
      "f.ts": 'const a = () => import("./a");\nconst b = () => import(\n  `./b`\n);\n// import(`./${n}`)\ntype T = import("./t").T;',
    };
    expect(untraceable(tree, ["react"])).toEqual(["a.ts: import.meta.glob", "b.ts: @/cell/LiveCell", "c.ts: #cell", "c.ts: ~/cell/LiveCell", "d.tsx: import() of a path built at run time", "e.ts: import() of a path built at run time"]);
  });

  it("lists only parts that exist, so a rename never turns a file into core unseen", () => {
    const missing = [...VALIDATION, ...DEVELOPER, ...CORE_IN_FLOOR, CHOOSES_THE_PARTS].filter((p) => !Object.keys(SOURCES).some((f) => f.startsWith(p)));
    expect(missing).toEqual([]);
  });

  it.each([
    ["static", "main.tsx", 'import { LiveCell } from "./cell/LiveCell";', "cell/LiveCell.tsx"],
    ["type-only", "main.tsx", 'import type { X } from "./cell/LiveCell";', "cell/LiveCell.tsx"],
    ["lazy", "main.tsx", 'const load = () => import("./cell/LiveCell");', "cell/LiveCell.tsx"],
    ["re-export", "main.tsx", 'export * from "./cell/LiveCell";', "cell/LiveCell.tsx"],
    ["held as a string", "main.tsx", 'const PAGE = "./cell/LiveCell.tsx";', "cell/LiveCell.tsx"],
    ["stylesheet", "state/a.ts", 'import "../floor/row.styles.css";', "floor/row.styles.css"],
    ["a folder's index", "cell/LiveCell.tsx", 'export * from "../validation";', "validation/index.ts"],
    ["named .js", "main.tsx", 'import "./cell/LiveCell.js";', "cell/LiveCell.tsx"],
    ["from the root", "main.tsx", 'import "/src/cell/LiveCell";', "cell/LiveCell.tsx"],
    ["with a query", "main.tsx", 'import x from "./cell/LiveCell.tsx?url&inline";', "cell/LiveCell.tsx"],
    ["@import in a sheet", "styles.css", '@import "./floor/row.styles.css";', "floor/row.styles.css"],
    ["@import with no ./", "styles.css", "@import 'floor/row.styles.css' screen;", "floor/row.styles.css"],
    ["unquoted url()", "styles.css", "@import url(floor/row.styles.css);", "floor/row.styles.css"],
    ["core to validation", "main.tsx", 'import "./validation/Home";', "validation/Home.tsx"],
    ["validation to developer", "validation/Home.tsx", 'import "../cell/LiveCell";', "cell/LiveCell.tsx"],
    ["a part to the chooser", "validation/Home.tsx", 'import "../editions";', "editions.ts"],
    ["developer to validation", "cell/LiveCell.tsx", 'import "../validation/Home";', "validation/Home.tsx"],
  ])("finds a crossing: %s", (_how, from, code, to) => {
    const tree = { "main.tsx": "", "cell/LiveCell.tsx": "", "floor/row.styles.css": "", "validation/Home.tsx": "", "validation/index.ts": "", "editions.ts": "" };
    expect(crossings({ ...tree, [from]: code })).toEqual([`${from} -> ${to}`]);
  });

  it("reads `.` and `..` as that folder's index", () => {
    const tree = { "floor/index.ts": "", "floor/TopBar.tsx": 'import ".";', "floor/deep/a.ts": 'import "..";' };
    expect(importsOf("floor/TopBar.tsx", tree)).toEqual(["floor/index.ts"]);
    expect(importsOf("floor/deep/a.ts", tree)).toEqual(["floor/index.ts"]);
  });

  it("reports a new pair and a stale one", () => {
    expect(complaints(["old"], ["old"])).toEqual({ forbidden: [], stale: [] });
    expect(complaints(["new"], ["old"])).toEqual({ forbidden: ["new"], stale: ["old"] });
  });
});
