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
    // Vitest blanks stylesheets by default; the style guards read the real source via ?raw
    // (styles.css, *.styles.css, the Floor's floor.css and the self-hosted @font-face files)
    css: { include: [/styles\.css/, /floor\.css/, /@fontsource\/dm-(sans|mono)\//] },
  },
});
