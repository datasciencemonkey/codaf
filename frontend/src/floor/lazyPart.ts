import { useCallback, useEffect, useRef, useState } from "react";

/** A part of the app that is downloaded when it is first wanted, and then kept. */
export interface LazyPart<T> {
  readonly loaded: T | null;
  load(): Promise<T>;
}

export function lazyPart<T>(read: () => Promise<T>): LazyPart<T> {
  let loaded: T | null = null;
  return {
    get loaded() {
      return loaded;
    },
    load: async () => (loaded ??= await read()),
  };
}

/**
 * Put back every stylesheet that failed to load. Vite asks for a chunk's stylesheet once and never
 * again, so without this a second try would draw the screens with no styles.
 */
async function relinkStylesheets(): Promise<void> {
  const dead = [...document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]')].filter((link) => !link.sheet);
  await Promise.all(
    dead.map(
      (link) =>
        new Promise<void>((resolve, reject) => {
          const again = link.cloneNode() as HTMLLinkElement;
          again.onload = () => resolve();
          again.onerror = () => reject(new Error(`Couldn't load ${again.href}`));
          link.replaceWith(again);
        })
    )
  );
}

export interface LazyPartState<T> {
  part: T | null;
  loading: boolean;
  /** How many tries in a row failed. */
  failures: number;
  retry(): void;
}

/** Loads `source` once it is `wanted`; a failed load is tried again when asked, or when next wanted. */
export function useLazyPart<T>(source: LazyPart<T>, wanted: boolean): LazyPartState<T> {
  const [state, setState] = useState({ loading: false, failures: 0 });
  const inFlight = useRef(false);
  const failed = useRef(false);
  const load = useCallback(() => {
    if (inFlight.current || source.loaded) return;
    inFlight.current = true;
    setState((s) => ({ ...s, loading: true }));
    const done = (ok: boolean) => {
      inFlight.current = false;
      failed.current = !ok;
      setState((s) => ({ loading: false, failures: ok ? 0 : s.failures + 1 }));
    };
    void (failed.current ? relinkStylesheets() : Promise.resolve())
      .then(() => source.load())
      .then(
        () => done(true),
        () => done(false)
      );
  }, [source]);
  useEffect(() => {
    if (wanted) load();
  }, [wanted, load]);
  return { part: source.loaded, ...state, retry: load };
}
