import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useApi } from "../api/context";
import type { ValidationsApi, ValidationView } from "../api/validations";
import { ApiError } from "../api/views";
import { useUnsaved } from "./unsaved";

/**
 * Live state for the validation screens (#379). No timers: a page reads when it opens, when the
 * server says something changed, when the owner comes back to it, and after its own writes.
 */
const asError = (err: unknown) => (err instanceof ApiError ? err : new ApiError(0, "Couldn't reach PartyFact. Try again.", "network"));

/** Calls `back` when the owner returns to this page. */
function useReturn(back: () => void) {
  useEffect(() => {
    const onVisible = () => document.visibilityState === "visible" && back();
    window.addEventListener("focus", back);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.removeEventListener("focus", back);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [back]);
}

export interface Reading<T> {
  view: T | null;
  /** The last read's error; the last good view stays on screen. */
  error: ApiError | null;
  read(): void;
}

/** One view with at most one read in the air: asked for again meanwhile, it reads once more after. */
export function useReading<T>(fetchIt: () => Promise<T>) {
  const [view, setView] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const flight = useRef({ reading: false, again: false, writes: 0, gone: false });
  useEffect(() => {
    flight.current.gone = false;
    return () => void (flight.current.gone = true);
  }, []);
  const read = useCallback(() => {
    const f = flight.current;
    if (f.reading) {
      f.again = true;
      return;
    }
    f.reading = true;
    const before = f.writes;
    void fetchIt()
      // A read that began before a write landed may be from before it: drop it, and read again
      .then((next) => (f.writes === before ? (setView(next), setError(null)) : void (f.again = true)))
      .catch((err: unknown) => setError(asError(err)))
      .finally(() => {
        f.reading = false;
        if (f.again && !f.gone) {
          f.again = false;
          read();
        }
      });
  }, [fetchIt]);
  /** What a write answered: newer than any read that began before it. */
  const put = useCallback((next: T) => {
    flight.current.writes += 1;
    setView(next);
    setError(null);
  }, []);
  /** Someone else's read of the same view failed: what is on screen is no longer known to be true. */
  const fail = useCallback((err: unknown) => setError(asError(err)), []);
  return { view, error, read, put, fail };
}

export function useValidationList() {
  const { validations } = useApi();
  const { view, error, read } = useReading(useCallback(() => validations.list(), [validations]));
  useEffect(read, [read]);
  useReturn(read);
  return { view, error, read };
}

export function useSettings() {
  const { validations } = useApi();
  const { view, error, read, put } = useReading(useCallback(() => validations.getSettings(), [validations]));
  useEffect(read, [read]);
  useReturn(read);
  return { view, error, read, put };
}

/** Runs one write on the open validation and shows what it answered. Rejects with an `ApiError`. */
export type Write = (change: (api: ValidationsApi, id: string) => Promise<ValidationView>) => Promise<ValidationView>;

export interface OpenValidation extends Reading<ValidationView> {
  write: Write;
  /** False while the page is not told about changes; coming back to it connects again. */
  live: boolean;
}

export function useValidation(id: string): OpenValidation {
  const { validations } = useApi();
  const { view, error, read, put } = useReading(useCallback(() => validations.get(id), [validations, id]));
  const [live, setLive] = useState(true);
  const stream = useRef<EventSource | null>(null);
  const connect = useCallback(() => {
    if (stream.current && stream.current.readyState !== 2) return;
    const es = validations.openStream(id);
    stream.current = es;
    setLive(es !== null);
    if (!es) return;
    // The first `changed` comes on connecting, so it covers what a dropped stream missed
    es.addEventListener("changed", () => {
      setLive(true);
      read();
    });
    // The browser connects again by itself unless it closed the stream for good
    es.onerror = () => setLive(es.readyState !== 2);
  }, [validations, id, read]);
  useEffect(() => {
    read();
    connect();
    return () => {
      stream.current?.close();
      stream.current = null;
    };
  }, [read, connect]);
  useReturn(
    useCallback(() => {
      read();
      connect();
    }, [read, connect])
  );
  const write = useCallback<Write>(
    async (change) => {
      try {
        const next = await change(validations, id);
        put(next);
        return next;
      } catch (err) {
        if ((err as Error)?.name === "AbortError") throw err;
        throw asError(err);
      }
    },
    [validations, id, put]
  );
  return useMemo(() => ({ view, error, read, write, live }), [view, error, read, write, live]);
}

export interface Doing {
  busy: boolean;
  error: ApiError | null;
  /** True when it worked. Ignored while one is running. */
  run(work: () => Promise<unknown>): Promise<boolean>;
  clear(): void;
}

/** One button's work: busy while it runs, and what the server said if it did not. */
export function useDoing(): Doing {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const running = useRef(false);
  const run = useCallback(async (work: () => Promise<unknown>) => {
    if (running.current) return false;
    running.current = true;
    setBusy(true);
    setError(null);
    try {
      await work();
      return true;
    } catch (err) {
      if ((err as Error)?.name !== "AbortError") setError(asError(err));
      return false;
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, []);
  const clear = useCallback(() => setError(null), []);
  return { busy, error, run, clear };
}

/**
 * Text the owner is typing, kept in this tab until it is saved: a reload or a detour loses nothing. While it is not saved the
 * page keeps its stage. `elsewhere`: a form for the same text is also below the step, under Prove.
 */
export function useDraft(key: string, saved: string, elsewhere = true) {
  const [text, set, done] = useKept(key, saved);
  const { touch, clear } = useUnsaved(key, elsewhere);
  return [
    text,
    useCallback((next: string) => { touch(); set(next); }, [touch, set]),
    useCallback(() => { done(); clear(); }, [done, clear]),
  ] as const;
}

/** A text that this tab remembers, and that is nothing to save. */
export function useKept(key: string, saved: string) {
  const name = `pf-val-draft:${key}`;
  const [text, setText] = useState(() => {
    try {
      return window.sessionStorage.getItem(name) ?? saved;
    } catch {
      return saved;
    }
  });
  const set = useCallback(
    (next: string) => {
      setText(next);
      try {
        window.sessionStorage.setItem(name, next);
      } catch {
        // Storage unavailable: it holds until a reload
      }
    },
    [name]
  );
  const done = useCallback(() => {
    try {
      window.sessionStorage.removeItem(name);
    } catch {
      // Nothing was stored
    }
  }, [name]);
  return [text, set, done] as const;
}
