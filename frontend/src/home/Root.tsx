import { lazy, Suspense, useSyncExternalStore, type ReactNode } from "react";
import { App } from "../App";
import { Home } from "./Home";
import { Launch } from "./Launch";
import { resolvePageRoute } from "./routes";

// The Floorplan preview is its own chunk, fetched only when #floor opens (spec §8.1)
const FloorRoot = lazy(() => import("../floor/FloorRoot").then((m) => ({ default: m.FloorRoot })));

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

const readHash = () => window.location.hash;

interface RootProps {
  /** The workstation to show for its hashes. Tests pass a fixture-mode App. */
  workstation?: ReactNode;
  /** The Launch page for #launch. Tests pass one on the fake secure-code client. */
  launch?: ReactNode;
  /** The Floorplan preview for #floor (spec §2.1). Tests pass their own. */
  floor?: ReactNode;
}

/**
 * The app's route switch (design spec §5). The bare URL, #home and Home's section anchors open
 * Home, #launch opens Launch, #floor opens the Floorplan preview, and every other hash mounts the
 * workstation, which then does its own tab routing exactly as before.
 */
export function Root({ workstation = <App />, launch = <Launch />, floor = <FloorRoot /> }: RootProps) {
  const route = resolvePageRoute(useSyncExternalStore(subscribe, readHash, () => ""));
  if (route === "workstation") return <>{workstation}</>;
  if (route === "floor") return <Suspense fallback={null}>{floor}</Suspense>;
  if (route === "home") return <Home />;
  return <>{launch}</>;
}
