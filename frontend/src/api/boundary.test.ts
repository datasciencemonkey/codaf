import { describe, expect, it } from "vitest";

// Floorplan spec §7.1 (D8, #201): the frontend talks HTTP only through `src/api/`. Vite reads
// every source file as text here, so a new `fetch(` anywhere else fails this test.
const SOURCES = import.meta.glob<string>("../**/*.{ts,tsx}", {
  query: "?raw",
  import: "default",
  eager: true,
});

const isTest = (path: string) => /\.test\.tsx?$/.test(path);
// Vite names this folder's own files "./x" and everything else "../<dir>/x"
const inApi = (path: string) => path.startsWith("./") || path.startsWith("../api/");

function offenders(pattern: RegExp, where: (path: string) => boolean): string[] {
  return Object.entries(SOURCES)
    .filter(([path, text]) => where(path) && !isTest(path) && pattern.test(text))
    .map(([path]) => path)
    .sort();
}

describe("the api boundary", () => {
  it("keeps every fetch(, new EventSource( and new WebSocket( inside src/api", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(50);
    // A bare global call; `transport.fetch(` is the seam and is allowed
    expect(offenders(/(?<![\w.$])fetch\(|new EventSource\(/, (p) => !inApi(p))).toEqual([]);
    // Open terminal's socket too (#349); the parked local terminal keeps its own until it returns
    expect(offenders(/new WebSocket\(/, (p) => !inApi(p) && p !== "../terminal/TerminalView.tsx")).toEqual([]);
  });

  it("sends every request through Http, so every write gets the CSRF recovery (#336)", () => {
    // `http.fetch` / `http.send` / `http.write`; only http.ts itself touches a transport
    expect(offenders(/[tT]ransport\.fetch\(/, (p) => p !== "./http.ts")).toEqual([]);
  });

  it("keeps URLs out of the Floor: it reads the API through hooks only", () => {
    // A URL literal ("/api/…"), not an import path ("../api/…")
    const url = /["'`]\/api\//;
    expect(offenders(url, (p) => p.startsWith("../floor/") || p.startsWith("../cell/"))).toEqual([]);
  });
});
