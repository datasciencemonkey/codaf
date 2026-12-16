import { useEffect, useRef, useState } from "react";

export const LIVE_REFRESH_INTERVAL_MS = 15_000;
export const LIVE_REFRESH_MAX_BACKOFF_MS = 60_000;
/** A focus and a visibilitychange inside this window trigger one refetch, not two. */
export const LIVE_REFRESH_COALESCE_MS = 1_000;

/** Resolves when fresh state is applied; rejects on a transient failure (network, 5xx). */
export type LiveRefreshFn = (signal: AbortSignal) => Promise<unknown>;

export interface LiveRefreshOptions {
  intervalMs?: number;
  maxBackoffMs?: number;
  coalesceMs?: number;
  enabled?: boolean;
  /**
   * Keep polling while the tab is hidden. Off by default (a hidden tab makes zero requests);
   * opt-in desktop notifications turn it on so a backgrounded tab still learns about new work.
   */
  pollWhileHidden?: boolean;
}

export interface LiveRefreshState {
  /** True after a failed background refresh until the next one succeeds. */
  reconnecting: boolean;
}

/** Delay before the next poll: the base interval, doubled per consecutive failure, capped. */
export function liveRefreshDelay(
  failures: number,
  intervalMs: number,
  maxBackoffMs: number
): number {
  if (failures <= 0) return intervalMs;
  return Math.min(intervalMs * 2 ** failures, Math.max(intervalMs, maxBackoffMs));
}

function isVisible(): boolean {
  return document.visibilityState === "visible";
}

/**
 * Keeps a pinned tab fresh: polls `refresh` every `intervalMs` while the tab is visible, makes
 * zero requests while it is hidden (unless `pollWhileHidden`), refetches as soon as the tab is
 * shown or focused, and never runs two refreshes at once. A failed refresh flips `reconnecting`
 * and backs off exponentially
 * (15s -> 30s -> 60s) instead of surfacing an error; the next success restores the cadence.
 */
export function useLiveRefresh(
  refresh: LiveRefreshFn,
  options: LiveRefreshOptions = {}
): LiveRefreshState {
  const {
    intervalMs = LIVE_REFRESH_INTERVAL_MS,
    maxBackoffMs = LIVE_REFRESH_MAX_BACKOFF_MS,
    coalesceMs = LIVE_REFRESH_COALESCE_MS,
    enabled = true,
    pollWhileHidden = false,
  } = options;
  const [reconnecting, setReconnecting] = useState(false);
  const refreshRef = useRef(refresh);

  useEffect(() => {
    refreshRef.current = refresh;
  }, [refresh]);

  useEffect(() => {
    if (!enabled) {
      setReconnecting(false);
      return;
    }
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let inFlight: AbortController | null = null;
    let failures = 0;
    let lastStartedAt = Number.NEGATIVE_INFINITY;
    const active = () => pollWhileHidden || isVisible();

    const clearTimer = () => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    };

    const schedule = () => {
      clearTimer();
      if (disposed || !active()) return;
      timer = setTimeout(onTick, liveRefreshDelay(failures, intervalMs, maxBackoffMs));
    };

    const run = async () => {
      const controller = new AbortController();
      inFlight = controller;
      lastStartedAt = Date.now();
      // Re-arm now so a refresh that never settles cannot stall the loop: its ticks just skip
      schedule();
      let ok = true;
      try {
        await refreshRef.current(controller.signal);
      } catch {
        ok = false;
      }
      inFlight = null;
      if (disposed) return;
      failures = ok ? 0 : failures + 1;
      setReconnecting(!ok);
      schedule();
    };

    function onTick() {
      timer = null;
      if (!active()) return;
      if (inFlight) {
        schedule();
        return;
      }
      void run();
    }

    const onWake = () => {
      if (!isVisible()) {
        if (!pollWhileHidden) clearTimer();
        return;
      }
      if (inFlight || Date.now() - lastStartedAt < coalesceMs) {
        if (timer === null) schedule();
        return;
      }
      void run();
    };

    document.addEventListener("visibilitychange", onWake);
    window.addEventListener("focus", onWake);
    schedule();

    return () => {
      disposed = true;
      clearTimer();
      inFlight?.abort();
      inFlight = null;
      document.removeEventListener("visibilitychange", onWake);
      window.removeEventListener("focus", onWake);
    };
  }, [enabled, intervalMs, maxBackoffMs, coalesceMs, pollWhileHidden]);

  return { reconnecting };
}
