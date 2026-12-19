import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    // The lazy `factoryScene` chunk carries the tree-shaken Three.js WebGL renderer (~555 kB)
    // and is only fetched when the topology strip mounts; the main entry stays near 300 kB.
    chunkSizeWarningLimit: 600,
  },
  test: {
    environment: "jsdom",
    globals: true,
    // Vitest blanks stylesheets by default; the style guards read the real source via ?raw
    // (styles.css, *.styles.css, the Home/Launch home.css and the self-hosted @font-face files)
    css: { include: [/styles\.css/, /home\.css/, /@fontsource\/dm-(sans|mono)\//] },
  },
});
