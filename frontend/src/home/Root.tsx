import { useSyncExternalStore, type ReactNode } from "react";
import { App } from "../App";
import { Home } from "./Home";
import { Launch } from "./Launch";
import { resolvePageRoute } from "./routes";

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
}

/**
 * The app's route switch (design spec §5). The bare URL, #home and Home's section anchors open
 * Home, #launch opens Launch, and every other hash mounts the workstation, which then does its
 * own tab routing exactly as before.
 */
export function Root({ workstation = <App />, launch = <Launch /> }: RootProps) {
  const route = resolvePageRoute(useSyncExternalStore(subscribe, readHash, () => ""));
  if (route === "workstation") return <>{workstation}</>;
  if (route === "home") return <Home />;
  return <>{launch}</>;
}
