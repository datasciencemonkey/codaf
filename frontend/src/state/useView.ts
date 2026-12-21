import { useMemo, useRef, useState } from "react";
import { ApiError } from "../api/views";
import type { Commit, LiveSlice } from "./useSession";

/**
 * One Floorplan view as live state (#201): the last good read, the last error, and the slice
 * `useLiveSync` loads with every refresh. A failed read keeps the last good view on screen; the
 * pinned-tab poll rethrows a network error or a 5xx so the session backs off.
 */
export interface ViewState<T> {
  /** The last good read; null until the first one lands. */
  view: T | null;
  /** The last read's error, cleared by the next good read. */
  error: ApiError | null;
  slice: LiveSlice;
}

const asApiError = (err: unknown) =>
  err instanceof ApiError ? err : new ApiError(0, "Couldn't reach PartyFact. Try again.", "network");

export function useView<T>(read: () => Promise<T>, { poll = false }: { poll?: boolean } = {}): ViewState<T> {
  const [view, setView] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const readRef = useRef(read);
  readRef.current = read;

  const slice = useMemo<LiveSlice>(() => {
    const load = async (rethrowTransient: boolean): Promise<Commit> => {
      try {
        const next = await readRef.current();
        return () => {
          setView(next);
          setError(null);
        };
      } catch (err) {
        const apiError = asApiError(err);
        if (rethrowTransient && apiError.transient) throw apiError;
        return () => setError(apiError);
      }
    };
    return { load: () => load(false), ...(poll ? { poll: () => load(true) } : {}) };
  }, [poll]);

  return { view, error, slice };
}
