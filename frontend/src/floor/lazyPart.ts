import { useCallback, useEffect, useRef, useState } from "react";

/** A part of the app that is downloaded when it is first wanted, and then kept. */
export interface LazyPart<T> {
  readonly loaded: T | null;
  load(): Promise<T>;
}

/**
 * `read` is an `import()`. When it fails on a stylesheet, Vite never asks for that sheet again: a
 * second try would draw the screens with no styles. So each try notes the sheets that failed (a
 * broken `<link>` looks the same as a good one afterwards), and the next one asks for them first.
 */
export function lazyPart<T>(read: () => Promise<T>): LazyPart<T> {
  let loaded: T | null = null;
  const broken = new Set<HTMLLinkElement>();
  const note = (e: Event) => {
    if (e.target instanceof HTMLLinkElement && e.target.rel === "stylesheet") broken.add(e.target);
  };
  const again = (link: HTMLLinkElement) =>
    new Promise<void>((resolve, reject) => {
      const next = link.cloneNode() as HTMLLinkElement;
      next.addEventListener("load", () => resolve());
      next.addEventListener("error", () => reject(new Error(`Couldn't load ${next.href}`)));
      broken.delete(link);
      link.replaceWith(next);
    });
  return {
    get loaded() {
      return loaded;
    },
    async load() {
      if (loaded) return loaded;
      // An element's error does not bubble, but it is seen on the way down
      document.addEventListener("error", note, true);
      try {
        await Promise.all([...broken].map(again));
        return (loaded = await read());
      } finally {
        document.removeEventListener("error", note, true);
      }
    },
  };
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
  const load = useCallback(() => {
    if (inFlight.current || source.loaded) return;
    inFlight.current = true;
    setState((s) => ({ ...s, loading: true }));
    const done = (ok: boolean) => {
      inFlight.current = false;
      setState((s) => ({ loading: false, failures: ok ? 0 : s.failures + 1 }));
    };
    void source.load().then(
      () => done(true),
      () => done(false)
    );
  }, [source]);
  useEffect(() => {
    if (wanted) load();
  }, [wanted, load]);
  return { part: source.loaded, ...state, retry: load };
}
