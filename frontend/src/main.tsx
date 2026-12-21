import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/dm-sans/400.css";
import "@fontsource/dm-sans/500.css";
import "@fontsource/dm-sans/600.css";
import "@fontsource/dm-sans/700.css";
import "@fontsource/dm-mono/400.css";
import "@fontsource/dm-mono/500.css";
import "./styles.css";
import { initialPageTheme } from "./floor/theme";
import { LoadBoundary } from "./LoadBoundary";

// Every URL opens the Floor's shell (Floorplan spec §2.1): Home on the bare URL (#301), the Floor at
// #floor. It is its own chunk, requested here as the entry runs, so the entry stays React and the
// base styles and the download starts at once.
const floorChunk = import("./floor/FloorRoot");
const FloorRoot = lazy(() => floorChunk.then((m) => ({ default: m.FloorRoot })));

// The owner's theme before the chunk arrives, so a dark page never flashes light first
document.documentElement.dataset.theme = initialPageTheme();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <LoadBoundary>
      <Suspense fallback={null}>
        <FloorRoot />
      </Suspense>
    </LoadBoundary>
  </StrictMode>
);
