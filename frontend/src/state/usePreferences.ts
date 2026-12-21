import { useCallback, useMemo, useState } from "react";
import type { NewPreferenceInput, PreferenceItem } from "../api/types";
import type { LiveSlice, Session } from "./useSession";

/** What the agent has learned (anti-injection preference store, invariant 7). */
export interface PreferencesState {
  preferences: PreferenceItem[];
  activate(prefId: string): Promise<void>;
  promote(prefId: string): Promise<void>;
  remove(prefId: string): Promise<void>;
  suggest(input: NewPreferenceInput): Promise<void>;
  slice: LiveSlice;
}

export function usePreferences(session: Session, initial?: PreferenceItem[]): PreferencesState {
  const { api, live, csrfToken, notify, refreshAll } = session;
  const [preferences, setPreferences] = useState<PreferenceItem[]>(initial ?? []);

  const slice = useMemo<LiveSlice>(
    () => ({
      async load() {
        const read = await api.preferences.list();
        return () => {
          if (read.data) setPreferences(read.data);
        };
      },
    }),
    [api]
  );

  // Each write says what it did, then reloads so every view shows the store's state
  const write = useCallback(
    async (run: () => ReturnType<typeof api.preferences.activate>, done: string) => {
      if (!live || !csrfToken) return;
      const reply = await run();
      if (reply.ok) {
        notify(done);
        await refreshAll();
      } else {
        notify(reply.error, "err");
      }
    },
    [live, csrfToken, notify, refreshAll]
  );

  return {
    preferences,
    activate: (id) => write(() => api.preferences.activate(id, csrfToken), `Activated preference ${id}`),
    promote: (id) =>
      write(() => api.preferences.promote(id, csrfToken), `Promoted preference ${id} to global`),
    remove: (id) => write(() => api.preferences.remove(id, csrfToken), `Removed preference ${id}`),
    suggest: (input) =>
      write(
        () => api.preferences.suggest(input, csrfToken),
        `Quarantined preference "${input.pref_key}" for review`
      ),
    slice,
  };
}
