import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/dm-sans/400.css";
import "@fontsource/dm-sans/500.css";
import "@fontsource/dm-sans/600.css";
import "@fontsource/dm-sans/700.css";
import "@fontsource/dm-mono/400.css";
import "@fontsource/dm-mono/500.css";
import "./styles.css";

// Every URL opens the Floor (Floorplan spec §2.1, after S9). It is its own chunk, requested here as
// the entry runs, so the entry stays React and the base styles and the download starts at once.
const floorChunk = import("./floor/FloorRoot");
const FloorRoot = lazy(() => floorChunk.then((m) => ({ default: m.FloorRoot })));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Suspense fallback={null}>
      <FloorRoot />
    </Suspense>
  </StrictMode>
);
