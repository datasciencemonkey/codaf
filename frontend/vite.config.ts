import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    // The lazy `three` chunk carries the tree-shaken Three.js WebGL renderer (~555 kB). Only the
    // Cell's scene module (`cell/cellScene`) imports it, and LiveCell loads that through a dynamic
    // import(), so it is fetched when a WebGL view mounts and never with the entry.
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        manualChunks: (id) => (id.includes("/node_modules/three/") ? "three" : undefined),
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/testSetup.ts"],
    // Vitest blanks stylesheets by default; the style guards read the real source via ?raw
    // (styles.css, *.styles.css, the Floor's floor.css and the self-hosted @font-face files).
    // Only the ?raw reads: a sheet a component imports stays blank in jsdom (#316). Injected,
    // the Floor's ~1,000 selectors overran nwsapi's 1,000-entry compiled-selector LRU, and every
    // getComputedStyle (each getByRole) recompiled them all: the Floor tests ran 3-4x slower
    // and timed out under load. No test asserts a computed style; the CUJs check the real layout.
    css: { include: [/styles\.css\?raw$/, /floor\.css\?raw$/, /@fontsource\/dm-(sans|mono)\//] },
  },
});
