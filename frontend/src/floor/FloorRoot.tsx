import { useEffect, useState } from "react";
import type { PartyFactApi } from "../api/client";
import { ApiProvider } from "../api/context";
import { FloorShell } from "./FloorShell";
import { useFloorRoute } from "./useFloorRoute";

/** `npm run dev:fake` runs the app on this scenario when the hash names none. */
const DEFAULT_SCENARIO = import.meta.env.MODE === "fake" ? "runsInFlight" : null;

/**
 * Every route: Home and the Floor are one shell. On the live API by default; in development
 * builds `?fake=<scenario>` in the hash (or `npm run dev:fake`) swaps in the in-memory backend
 * (spec §7.1). The fake is a dynamic import behind `import.meta.env.DEV`, so a production build
 * drops it entirely.
 */
export function FloorRoot() {
  const { fake } = useFloorRoute();
  const scenario = import.meta.env.DEV ? (fake ?? DEFAULT_SCENARIO) : null;
  const [loaded, setLoaded] = useState<{ scenario: string; api: PartyFactApi } | null>(null);

  useEffect(() => {
    if (!import.meta.env.DEV || !scenario) return;
    let stop = () => {};
    let cancelled = false;
    void import("../api/fake").then(({ autoAdvance, createFakeApi, isScenario }) => {
      if (cancelled) return;
      const api = createFakeApi(isScenario(scenario) ? scenario : "runsInFlight");
      stop = autoAdvance(api);
      setLoaded({ scenario, api });
    });
    return () => {
      cancelled = true;
      stop();
    };
  }, [scenario]);

  if (!scenario) return <FloorShell />;
  if (loaded?.scenario !== scenario) return null;
  return (
    <ApiProvider api={loaded.api} key={scenario}>
      <FloorShell />
    </ApiProvider>
  );
}
