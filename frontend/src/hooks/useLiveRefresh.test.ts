import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { liveRefreshDelay, useLiveRefresh, type LiveRefreshFn } from "./useLiveRefresh";

let visibility: DocumentVisibilityState = "visible";

function setVisibility(next: DocumentVisibilityState) {
  visibility = next;
  document.dispatchEvent(new Event("visibilitychange"));
}

/** Advance fake time and flush the refresh promise chain inside act(). */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function deferred() {
  let resolve!: () => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<void>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("liveRefreshDelay", () => {
  it("doubles the 15s interval per consecutive failure and caps it at 60s", () => {
    expect(liveRefreshDelay(0, 15_000, 60_000)).toBe(15_000);
    expect(liveRefreshDelay(1, 15_000, 60_000)).toBe(30_000);
    expect(liveRefreshDelay(2, 15_000, 60_000)).toBe(60_000);
    expect(liveRefreshDelay(3, 15_000, 60_000)).toBe(60_000);
    expect(liveRefreshDelay(12, 15_000, 60_000)).toBe(60_000);
  });
});

describe("useLiveRefresh", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    visibility = "visible";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    // Drop the own-property override so jsdom's prototype getter shows through again
    delete (document as unknown as Record<string, unknown>).visibilityState;
  });

  it("polls every 15s while visible, without firing on mount", async () => {
    const refresh = vi.fn<LiveRefreshFn>().mockResolvedValue(undefined);
    renderHook(() => useLiveRefresh(refresh, { intervalMs: 15_000 }));

    // The app already ran its full initial load; the hook only keeps it fresh afterwards
    expect(refresh).not.toHaveBeenCalled();
    await advance(14_999);
    expect(refresh).not.toHaveBeenCalled();
    await advance(1);
    expect(refresh).toHaveBeenCalledTimes(1);
    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(2);
    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(3);
  });

  it("makes zero requests while the tab is hidden and refetches the moment it is visible", async () => {
    const refresh = vi.fn<LiveRefreshFn>().mockResolvedValue(undefined);
    renderHook(() => useLiveRefresh(refresh, { intervalMs: 15_000 }));

    await advance(10_000);
    act(() => setVisibility("hidden"));
    await advance(5 * 60_000);
    expect(refresh).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);

    act(() => setVisibility("visible"));
    await advance(0);
    expect(refresh).toHaveBeenCalledTimes(1);
    // The cadence restarts from that refetch
    await advance(14_999);
    expect(refresh).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("arms no timer when a refresh settles after the tab was hidden mid-flight", async () => {
    const pending = deferred();
    const refresh = vi
      .fn<LiveRefreshFn>()
      .mockImplementationOnce(() => pending.promise)
      .mockResolvedValue(undefined);
    renderHook(() => useLiveRefresh(refresh, { intervalMs: 15_000 }));

    await advance(15_000);
    act(() => setVisibility("hidden"));
    await act(async () => {
      pending.resolve();
    });
    expect(vi.getTimerCount()).toBe(0);
    await advance(5 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("stays idle when mounted in a hidden tab until it becomes visible", async () => {
    visibility = "hidden";
    const refresh = vi.fn<LiveRefreshFn>().mockResolvedValue(undefined);
    renderHook(() => useLiveRefresh(refresh, { intervalMs: 15_000 }));

    await advance(60_000);
    expect(refresh).not.toHaveBeenCalled();
    act(() => setVisibility("visible"));
    await advance(0);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("refetches on window focus and coalesces a focus that lands with visibilitychange", async () => {
    const refresh = vi.fn<LiveRefreshFn>().mockResolvedValue(undefined);
    renderHook(() => useLiveRefresh(refresh, { intervalMs: 15_000 }));

    await advance(4_000);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(refresh).toHaveBeenCalledTimes(1);

    // Switching back to a tab fires visibilitychange and focus together: one request, not two
    act(() => {
      setVisibility("visible");
      window.dispatchEvent(new Event("focus"));
    });
    await advance(500);
    expect(refresh).toHaveBeenCalledTimes(1);

    await advance(1_000);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("never stacks requests: a tick or focus while a refresh is in flight is skipped", async () => {
    const pending = deferred();
    const refresh = vi
      .fn<LiveRefreshFn>()
      .mockImplementationOnce(() => pending.promise)
      .mockResolvedValue(undefined);
    renderHook(() => useLiveRefresh(refresh, { intervalMs: 15_000 }));

    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(1);
    await advance(45_000);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(refresh).toHaveBeenCalledTimes(1);

    await act(async () => {
      pending.resolve();
    });
    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("backs off 15s -> 30s -> 60s (capped) while reconnecting and recovers on success", async () => {
    const refresh = vi
      .fn<LiveRefreshFn>()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new Error("HTTP 502"))
      .mockRejectedValueOnce(new Error("HTTP 503"))
      .mockResolvedValue(undefined);
    const { result } = renderHook(() => useLiveRefresh(refresh, { intervalMs: 15_000 }));
    expect(result.current.reconnecting).toBe(false);

    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(result.current.reconnecting).toBe(true);

    await advance(29_999);
    expect(refresh).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(refresh).toHaveBeenCalledTimes(2);
    expect(result.current.reconnecting).toBe(true);

    await advance(59_999);
    expect(refresh).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(refresh).toHaveBeenCalledTimes(3);

    // Capped: the fourth attempt comes 60s later, not 120s
    await advance(60_000);
    expect(refresh).toHaveBeenCalledTimes(4);
    expect(result.current.reconnecting).toBe(false);

    // Back to the calm 15s cadence after recovery
    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(5);
    expect(result.current.reconnecting).toBe(false);
  });

  it("tears down timers and listeners on unmount and aborts the in-flight refresh", async () => {
    const pending = deferred();
    let seenSignal: AbortSignal | null = null;
    const refresh = vi.fn<LiveRefreshFn>((signal) => {
      seenSignal = signal;
      return pending.promise;
    });
    const docRemove = vi.spyOn(document, "removeEventListener");
    const winRemove = vi.spyOn(window, "removeEventListener");
    const { unmount } = renderHook(() => useLiveRefresh(refresh, { intervalMs: 15_000 }));

    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(seenSignal!.aborted).toBe(false);

    unmount();
    expect(seenSignal!.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
    expect(docRemove).toHaveBeenCalledWith("visibilitychange", expect.any(Function));
    expect(winRemove).toHaveBeenCalledWith("focus", expect.any(Function));

    await act(async () => {
      pending.reject(new DOMException("Aborted", "AbortError"));
    });
    act(() => {
      setVisibility("visible");
      window.dispatchEvent(new Event("focus"));
    });
    await advance(5 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("keeps polling a hidden tab when pollWhileHidden is on, and goes quiet again when it is off", async () => {
    // Opt-in desktop notifications (#113) need fresh attention while the owner is elsewhere
    const refresh = vi.fn<LiveRefreshFn>().mockResolvedValue(undefined);
    const { rerender } = renderHook(
      ({ pollWhileHidden }) => useLiveRefresh(refresh, { intervalMs: 15_000, pollWhileHidden }),
      { initialProps: { pollWhileHidden: true } }
    );

    act(() => setVisibility("hidden"));
    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(1);
    await advance(30_000);
    expect(refresh).toHaveBeenCalledTimes(3);

    rerender({ pollWhileHidden: false });
    await advance(5 * 60_000);
    expect(refresh).toHaveBeenCalledTimes(3);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("does nothing while disabled and starts polling once enabled", async () => {
    const refresh = vi.fn<LiveRefreshFn>().mockResolvedValue(undefined);
    const { rerender } = renderHook(
      ({ enabled }) => useLiveRefresh(refresh, { intervalMs: 15_000, enabled }),
      { initialProps: { enabled: false } }
    );

    await advance(60_000);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(refresh).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);

    rerender({ enabled: true });
    await advance(15_000);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("always calls the latest refresh callback without restarting the cadence", async () => {
    const first = vi.fn<LiveRefreshFn>().mockResolvedValue(undefined);
    const second = vi.fn<LiveRefreshFn>().mockResolvedValue(undefined);
    const { rerender } = renderHook(({ fn }) => useLiveRefresh(fn, { intervalMs: 15_000 }), {
      initialProps: { fn: first },
    });

    await advance(10_000);
    rerender({ fn: second });
    await advance(5_000);
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });
});
