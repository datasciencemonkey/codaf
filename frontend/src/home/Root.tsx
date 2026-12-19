import { useSyncExternalStore, type ReactNode } from "react";
import { App } from "../App";
import { PageShell } from "./PageShell";
import { resolvePageRoute } from "./routes";

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

const readHash = () => window.location.hash;

interface RootProps {
  /** The workstation to show for its hashes. Tests pass a fixture-mode App. */
  workstation?: ReactNode;
}

/**
 * The app's route switch (design spec §5). The bare URL, #home and Home's section anchors open
 * Home, #launch opens Launch, and every other hash mounts the workstation, which then does its
 * own tab routing exactly as before.
 */
export function Root({ workstation = <App /> }: RootProps) {
  const route = resolvePageRoute(useSyncExternalStore(subscribe, readHash, () => ""));
  if (route === "workstation") return <>{workstation}</>;
  // Packages 3 and 4 render Home and Launch here, each inside its PageShell
  return <PageShell page={route} />;
}
