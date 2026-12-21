import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  NOTIFICATIONS_STORAGE_KEY,
  notificationToggleNotice,
  useAttentionNotifications,
  useNotificationPreference,
  type AttentionNotificationsOptions,
  type DesktopNotice,
} from "./useAttentionNotifications";

// Issue #113, on the Floor since #260: opt-in desktop pings for what is new, never for what was
// already there, and never while the owner is looking at the tab.

class FakeNotification {
  static permission: NotificationPermission = "granted";
  static requestPermission = vi.fn(async (): Promise<NotificationPermission> => "granted");
  static instances: FakeNotification[] = [];
  static throwOnConstruct = false;

  onclick: ((ev: Event) => void) | null = null;
  close = vi.fn();

  constructor(
    public title: string,
    public options: NotificationOptions = {}
  ) {
    if (FakeNotification.throwOnConstruct) {
      throw new TypeError("Illegal constructor. Use ServiceWorkerRegistration.showNotification()");
    }
    FakeNotification.instances.push(this);
  }
}

const notice = (key: string, once = false): DesktopNotice => ({ key, title: `Title ${key}`, body: `Body ${key}`, once });

function renderNotifications(initial: Partial<AttentionNotificationsOptions<DesktopNotice>> = {}) {
  const onOpen = vi.fn();
  const props: AttentionNotificationsOptions<DesktopNotice> = { notices: [], enabled: true, onOpen, ...initial };
  const view = renderHook((p: AttentionNotificationsOptions<DesktopNotice>) => useAttentionNotifications(p), {
    initialProps: props,
  });
  const update = (next: Partial<AttentionNotificationsOptions<DesktopNotice>>) => {
    Object.assign(props, next);
    view.rerender({ ...props });
  };
  return { ...view, update, onOpen };
}

const titles = () => FakeNotification.instances.map((n) => n.title);

describe("useAttentionNotifications", () => {
  let focused = false;
  beforeEach(() => {
    FakeNotification.permission = "granted";
    FakeNotification.instances = [];
    FakeNotification.throwOnConstruct = false;
    vi.stubGlobal("Notification", FakeNotification);
    focused = false;
    vi.spyOn(document, "hasFocus").mockImplementation(() => focused);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("seeds silently from the first loaded batch, then pings once per new notice", () => {
    const { update } = renderNotifications({ notices: [], ready: false });
    update({ notices: [notice("a"), notice("b")], ready: true });
    expect(titles()).toEqual([]);

    update({ notices: [notice("a"), notice("b"), notice("c")] });
    expect(titles()).toEqual(["Title c"]);
    expect(FakeNotification.instances[0].options).toEqual({ body: "Body c", tag: "partyfact:c" });
    // A 15 s poll returns the same notices as a fresh array
    update({ notices: [notice("c"), notice("a"), notice("b")] });
    expect(titles()).toEqual(["Title c"]);
  });

  it("pings again when a notice leaves and comes back, unless it is a once-only one", () => {
    const { update } = renderNotifications({ notices: [] });
    update({ notices: [notice("flag"), notice("shipped", true)] });
    update({ notices: [] });
    update({ notices: [notice("flag"), notice("shipped", true)] });
    expect(titles()).toEqual(["Title flag", "Title shipped", "Title flag"]);
  });

  it("stays quiet while disabled or while the tab has focus, and replays nothing after", () => {
    const { update } = renderNotifications({ notices: [], enabled: false });
    update({ notices: [notice("a")] });
    update({ enabled: true });
    focused = true;
    update({ notices: [notice("a"), notice("b")] });
    expect(titles()).toEqual([]);

    focused = false;
    update({ notices: [notice("a"), notice("b"), notice("c")] });
    expect(titles()).toEqual(["Title c"]);
  });

  it.each(["default", "denied"] as NotificationPermission[])("never constructs a notification while permission is %s", (permission) => {
    FakeNotification.permission = permission;
    const { update } = renderNotifications({ notices: [] });
    expect(() => update({ notices: [notice("a")] })).not.toThrow();
    expect(FakeNotification.instances).toHaveLength(0);
  });

  it("does not throw where the Notification API is missing or its constructor is illegal", () => {
    vi.stubGlobal("Notification", undefined);
    const missing = renderNotifications({ notices: [] });
    expect(() => missing.update({ notices: [notice("a")] })).not.toThrow();

    vi.stubGlobal("Notification", FakeNotification);
    FakeNotification.throwOnConstruct = true;
    const illegal = renderNotifications({ notices: [] });
    expect(() => illegal.update({ notices: [notice("a")] })).not.toThrow();
    expect(FakeNotification.instances).toHaveLength(0);
  });

  it("focuses the window, opens what it named and closes the toast on click", () => {
    const focus = vi.spyOn(window, "focus").mockImplementation(() => undefined);
    const { update, onOpen } = renderNotifications({ notices: [] });
    const latest = vi.fn();
    update({ notices: [notice("a")] });
    // The newest callback wins even if the Floor re-renders with a new closure
    update({ onOpen: latest });

    const toast = FakeNotification.instances[0];
    act(() => toast.onclick?.(new Event("click")));
    expect(focus).toHaveBeenCalledTimes(1);
    expect(onOpen).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledWith(notice("a"));
    expect(toast.close).toHaveBeenCalledTimes(1);
  });
});

describe("useNotificationPreference", () => {
  beforeEach(() => {
    FakeNotification.permission = "default";
    FakeNotification.requestPermission = vi.fn(async (): Promise<NotificationPermission> => {
      FakeNotification.permission = "granted";
      return "granted";
    });
    vi.stubGlobal("Notification", FakeNotification);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("starts off, asks for permission on the first click and remembers the opt-in", async () => {
    const { result } = renderHook(() => useNotificationPreference());
    expect(result.current.enabled).toBe(false);

    let outcome: string | undefined;
    await act(async () => {
      outcome = await result.current.toggle();
    });
    expect(FakeNotification.requestPermission).toHaveBeenCalledTimes(1);
    expect(outcome).toBe("enabled");
    expect(result.current.enabled).toBe(true);
    expect(window.localStorage.getItem(NOTIFICATIONS_STORAGE_KEY)).toBe("true");

    await act(async () => {
      outcome = await result.current.toggle();
    });
    expect(outcome).toBe("disabled");
    expect(result.current.enabled).toBe(false);
    expect(window.localStorage.getItem(NOTIFICATIONS_STORAGE_KEY)).toBe("false");
  });

  it("reads as on only while the browser still grants permission", () => {
    window.localStorage.setItem(NOTIFICATIONS_STORAGE_KEY, "true");
    FakeNotification.permission = "granted";
    const { result, rerender } = renderHook(() => useNotificationPreference());
    expect(result.current.enabled).toBe(true);

    // The site was blocked in the browser's settings while the page stayed open
    FakeNotification.permission = "denied";
    rerender();
    expect(result.current.enabled).toBe(false);
  });

  it("reports a blocked site without prompting again", async () => {
    FakeNotification.permission = "denied";
    const { result } = renderHook(() => useNotificationPreference());
    let outcome: string | undefined;
    await act(async () => {
      outcome = await result.current.toggle();
    });
    expect(outcome).toBe("denied");
    expect(FakeNotification.requestPermission).not.toHaveBeenCalled();
    expect(result.current.enabled).toBe(false);
  });

  it("stays off when the owner dismisses or rejects the permission prompt", async () => {
    FakeNotification.requestPermission = vi.fn(async (): Promise<NotificationPermission> => "denied");
    const { result } = renderHook(() => useNotificationPreference());
    let outcome: string | undefined;
    await act(async () => {
      outcome = await result.current.toggle();
    });
    expect(outcome).toBe("denied");
    expect(result.current.enabled).toBe(false);
    expect(window.localStorage.getItem(NOTIFICATIONS_STORAGE_KEY)).toBeNull();
  });

  it("reports an unsupported browser instead of throwing", async () => {
    vi.stubGlobal("Notification", undefined);
    const { result } = renderHook(() => useNotificationPreference());
    let outcome: string | undefined;
    await act(async () => {
      outcome = await result.current.toggle();
    });
    expect(outcome).toBe("unsupported");
    expect(result.current.enabled).toBe(false);
  });

  it("phrases a calm line for every outcome", () => {
    expect(notificationToggleNotice("enabled")).toEqual({
      text: "On. PartyFact notifies you when a run needs you or ships, while this tab is in the background.",
      tone: "ok",
    });
    expect(notificationToggleNotice("disabled").text).toBe("Off.");
    expect(notificationToggleNotice("denied")).toEqual({
      text: "Notifications are blocked for this site. Allow them in your browser's site settings, then try again.",
      tone: "warn",
    });
    expect(notificationToggleNotice("unsupported")).toEqual({
      text: "This browser can't show desktop notifications.",
      tone: "warn",
    });
  });
});
