/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import pkg from "../../package.json";
import mainSrc from "../main.tsx?raw";

// The app CSP allows fonts from 'self' only, so DM Sans and DM Mono are bundled from the public
// @fontsource packages (design spec §4.2, §12). Their OFL-1.1 licences ship in the repo.

const licences = import.meta.glob("../../licenses/*.txt", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const fontCss = import.meta.glob(
  [
    "../../node_modules/@fontsource/dm-sans/{400,500,600,700}.css",
    "../../node_modules/@fontsource/dm-mono/{400,500}.css",
  ],
  { query: "?raw", import: "default", eager: true }
) as Record<string, string>;

describe("self-hosted fonts", () => {
  it("depends on the public @fontsource packages for DM Sans and DM Mono", () => {
    expect(pkg.dependencies).toHaveProperty("@fontsource/dm-sans");
    expect(pkg.dependencies).toHaveProperty("@fontsource/dm-mono");
  });

  it("loads DM Mono 400 and 500 next to the DM Sans weights", () => {
    for (const weight of ["400", "500"]) {
      expect(mainSrc).toContain(`import "@fontsource/dm-mono/${weight}.css";`);
    }
    for (const weight of ["400", "500", "600", "700"]) {
      expect(mainSrc).toContain(`import "@fontsource/dm-sans/${weight}.css";`);
    }
  });

  it("only points @font-face at files bundled from the package, never a remote URL", () => {
    expect(Object.keys(fontCss)).toHaveLength(6);
    for (const [file, css] of Object.entries(fontCss)) {
      const urls = [...css.matchAll(/url\(([^)]+)\)/g)].map((m) => m[1]);
      expect(urls.length, file).toBeGreaterThan(0);
      for (const url of urls) expect(url, file).toMatch(/^\.\/files\/[a-z0-9-]+\.woff2?$/);
    }
  });

  it("ships the OFL-1.1 licence for both families", () => {
    const byName = Object.fromEntries(
      Object.entries(licences).map(([path, text]) => [path.split("/").pop(), text])
    );
    expect(byName["DM-Sans-OFL.txt"]).toContain("DM Sans Project Authors");
    expect(byName["DM-Mono-OFL.txt"]).toContain("DM Mono Project Authors");
    for (const text of [byName["DM-Sans-OFL.txt"], byName["DM-Mono-OFL.txt"]]) {
      expect(text).toContain("SIL Open Font License, Version 1.1");
    }
  });
});
