import { useSyncExternalStore, type ReactNode } from "react";
import { App } from "../App";
import { EventDisplaySvg } from "./eventDisplay/EventDisplaySvg";
import { ILLUSTRATIVE_EVENT } from "./eventDisplay/model";
import { Launch } from "./Launch";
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
  // Until package 3's Home page: the stage holds only the illustrative event display (#148)
  if (route === "home") {
    return (
      <PageShell page="home">
        <div className="pf-stage">
          <div className="pf-stage-detector">
            <EventDisplaySvg model={ILLUSTRATIVE_EVENT} />
          </div>
        </div>
      </PageShell>
    );
  }
  return <>{launch}</>;
}
