import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  NOTIFICATIONS_STORAGE_KEY,
  attentionNotificationKey,
  describeAttentionNotification,
  notificationToggleNotice,
  useAttentionNotifications,
  useNotificationPreference,
  type AttentionNotificationsOptions,
  type NotifiableAttentionItem,
} from "./useAttentionNotifications";

// Issue #113: opt-in desktop pings for new urgent work, never for what was already queued.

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

const question = (id: string): NotifiableAttentionItem => ({
  kind: "awaiting_input",
  id,
  run_id: id,
  factory_id: "codaf-demo",
  issue_number: 7,
});
const needsHuman = (id: string): NotifiableAttentionItem => ({
  kind: "needs_human",
  id,
  run_id: id,
  factory_id: "codaf-demo",
  issue_number: 8,
});
const failed = (id: string): NotifiableAttentionItem => ({
  kind: "failed",
  id,
  run_id: id,
  factory_id: "codaf-demo",
  issue_number: 9,
  attempt: 2,
});
const offline = (ageSeconds = 600): NotifiableAttentionItem => ({
  kind: "stale_heartbeat",
  id: "heartbeat:worker-1",
  age_seconds: ageSeconds,
});
const ticket: NotifiableAttentionItem = {
  kind: "ticket_approval",
  id: "codaf-demo#1",
  factory_id: "codaf-demo",
  issue_number: 1,
};
const gettingStarted: NotifiableAttentionItem = { kind: "getting_started", id: "getting_started" };

function renderNotifications(initial: Partial<AttentionNotificationsOptions> = {}) {
  const onFocusAttention = vi.fn();
  const props: AttentionNotificationsOptions = {
    items: [],
    enabled: true,
    onFocusAttention,
    ...initial,
  };
  const view = renderHook((p: AttentionNotificationsOptions) => useAttentionNotifications(p), {
    initialProps: props,
  });
  const update = (next: Partial<AttentionNotificationsOptions>) => {
    Object.assign(props, next);
    view.rerender({ ...props });
  };
  return { ...view, update, onFocusAttention };
}

describe("attention notification copy", () => {
  it("keys only the urgent kinds, and the offline worker as one condition", () => {
    expect(attentionNotificationKey(question("run-a"))).toBe("awaiting_input:run-a");
    expect(attentionNotificationKey(needsHuman("run-b"))).toBe("needs_human:run-b");
    expect(attentionNotificationKey(failed("run-c"))).toBe("failed:run-c");
    expect(attentionNotificationKey(offline())).toBe("stale_heartbeat");
    expect(attentionNotificationKey({ ...offline(), id: "heartbeat:worker-2" })).toBe(
      "stale_heartbeat"
    );
    expect(attentionNotificationKey(ticket)).toBeNull();
    expect(attentionNotificationKey(gettingStarted)).toBeNull();
    expect(attentionNotificationKey({ kind: "auth_warning", id: "auth:PAUSED_AUTH" })).toBeNull();
  });

  it("writes crisp plain-English titles and bodies from structured fields", () => {
    expect(describeAttentionNotification(question("run-a"))).toEqual({
      title: "PartyFact — Agent question needs your answer",
      body: "codaf-demo #7 is waiting for your answer in the Attention Queue.",
    });
    expect(describeAttentionNotification(needsHuman("run-b"))).toEqual({
      title: "PartyFact — Run needs human review",
      body: "codaf-demo #8 stopped and needs your review in the Attention Queue.",
    });
    expect(describeAttentionNotification(failed("run-c"))).toEqual({
      title: "PartyFact — Run failed",
      body: "codaf-demo #9 failed on attempt 2. Inspect or retry it in the Attention Queue.",
    });
    expect(describeAttentionNotification(offline(600))).toEqual({
      title: "PartyFact — Worker offline",
      body: "The factory worker heartbeat is 10 min old — queued runs will not start.",
    });
    expect(describeAttentionNotification({ kind: "stale_heartbeat", id: "heartbeat:w" })?.body).toBe(
      "The factory worker stopped reporting — queued runs will not start."
    );
    expect(describeAttentionNotification({ kind: "failed", id: "run-z", run_id: "run-z" })?.body).toBe(
      "Run run-z failed. Inspect or retry it in the Attention Queue."
    );
    expect(describeAttentionNotification(ticket)).toBeNull();
  });

  it("never copies untrusted agent prose, HTML or secrets into an OS notification", () => {
    // Built at runtime so the fixture never looks like a committed credential
    const fakePat = "ghp_" + "A".repeat(36);
    const fakeDapi = "dapi" + "0".repeat(32);
    const hostile = {
      ...question("run-x"),
      factory_id: "<img src=x onerror=alert(1)>\u0007demo",
      question: `Paste ${fakePat} here <b>now</b>`,
      summary: `<script>alert('xss')</script> token=${fakeDapi}`,
    } as NotifiableAttentionItem;
    const copy = describeAttentionNotification(hostile)!;
    const text = `${copy.title} ${copy.body}`;
    expect(text).not.toMatch(/[<>\u0000-\u001f]/);
    expect(text).not.toContain("ghp_");
    expect(text).not.toContain("dapi");
    expect(text).not.toContain("script");
    expect(text).not.toContain("Paste");
  });
});

describe("useAttentionNotifications", () => {
  beforeEach(() => {
    FakeNotification.permission = "granted";
    FakeNotification.instances = [];
    FakeNotification.throwOnConstruct = false;
    vi.stubGlobal("Notification", FakeNotification);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("seeds silently on the first loaded batch instead of blasting pre-existing items", () => {
    renderNotifications({ items: [question("run-a"), needsHuman("run-b"), offline()] });
    expect(FakeNotification.instances).toHaveLength(0);
  });

  it("waits for the first real batch while the queue is still loading", () => {
    const { update } = renderNotifications({ items: [], ready: false });
    update({ items: [question("run-a"), failed("run-c")], ready: true });
    expect(FakeNotification.instances).toHaveLength(0);

    update({ items: [question("run-a"), failed("run-c"), needsHuman("run-b")] });
    expect(FakeNotification.instances.map((n) => n.title)).toEqual([
      "PartyFact — Run needs human review",
    ]);
  });

  it("pings once per newly arrived urgent item and never again on later polls", () => {
    const { update } = renderNotifications({ items: [question("run-a")] });

    update({ items: [question("run-a"), failed("run-c"), ticket, gettingStarted] });
    expect(FakeNotification.instances).toHaveLength(1);
    expect(FakeNotification.instances[0].title).toBe("PartyFact — Run failed");
    expect(FakeNotification.instances[0].options.tag).toBe("codaf:failed:run-c");

    // A 15s poll returns the same queue as a fresh array
    update({ items: [question("run-a"), failed("run-c"), ticket, gettingStarted] });
    update({ items: [failed("run-c"), question("run-a")] });
    expect(FakeNotification.instances).toHaveLength(1);

    update({ items: [offline(), failed("run-c"), question("run-a")] });
    expect(FakeNotification.instances.map((n) => n.title)).toEqual([
      "PartyFact — Run failed",
      "PartyFact — Worker offline",
    ]);
  });

  it("pings again when an item leaves the queue and later comes back", () => {
    const { update } = renderNotifications({ items: [] });
    update({ items: [offline()] });
    update({ items: [offline(900)] });
    expect(FakeNotification.instances).toHaveLength(1);

    update({ items: [] });
    update({ items: [offline(240)] });
    expect(FakeNotification.instances).toHaveLength(2);
  });

  it("stays quiet while disabled and does not replay the queue when switched on", () => {
    const { update } = renderNotifications({ items: [question("run-a")], enabled: false });
    update({ items: [question("run-a"), needsHuman("run-b")] });
    expect(FakeNotification.instances).toHaveLength(0);

    update({ enabled: true });
    expect(FakeNotification.instances).toHaveLength(0);

    update({ items: [question("run-a"), needsHuman("run-b"), failed("run-c")] });
    expect(FakeNotification.instances.map((n) => n.title)).toEqual(["PartyFact — Run failed"]);
  });

  it.each(["default", "denied"] as NotificationPermission[])(
    "never constructs a notification while permission is %s",
    (permission) => {
      FakeNotification.permission = permission;
      const { update } = renderNotifications({ items: [] });
      expect(() => update({ items: [question("run-a")] })).not.toThrow();
      expect(FakeNotification.instances).toHaveLength(0);
    }
  );

  it("does not throw where the Notification API is missing or its constructor is illegal", () => {
    vi.unstubAllGlobals();
    vi.stubGlobal("Notification", undefined);
    const missing = renderNotifications({ items: [] });
    expect(() => missing.update({ items: [question("run-a")] })).not.toThrow();

    vi.stubGlobal("Notification", FakeNotification);
    FakeNotification.throwOnConstruct = true;
    const illegal = renderNotifications({ items: [] });
    expect(() => illegal.update({ items: [question("run-a")] })).not.toThrow();
    expect(FakeNotification.instances).toHaveLength(0);
  });

  it("focuses the window, opens the Attention Queue and closes the toast on click", () => {
    const focus = vi.spyOn(window, "focus").mockImplementation(() => undefined);
    const { update, onFocusAttention } = renderNotifications({ items: [] });
    const latest = vi.fn();
    update({ items: [question("run-a")] });
    // The newest callback wins even if App re-renders with a new closure
    update({ onFocusAttention: latest });

    const toast = FakeNotification.instances[0];
    act(() => toast.onclick?.(new Event("click")));
    expect(focus).toHaveBeenCalledTimes(1);
    expect(onFocusAttention).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledTimes(1);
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

  it("restores the opt-in only while the browser still grants permission", () => {
    window.localStorage.setItem(NOTIFICATIONS_STORAGE_KEY, "true");
    FakeNotification.permission = "granted";
    expect(renderHook(() => useNotificationPreference()).result.current.enabled).toBe(true);

    FakeNotification.permission = "denied";
    expect(renderHook(() => useNotificationPreference()).result.current.enabled).toBe(false);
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

  it("phrases a calm notice for every outcome", () => {
    expect(notificationToggleNotice("enabled").tone).toBe("ok");
    expect(notificationToggleNotice("disabled").text).toBe("Desktop notifications off");
    expect(notificationToggleNotice("denied")).toEqual({
      text: "Notifications are blocked for this site. Allow them in your browser's site settings, then try again.",
      tone: "warn",
    });
    expect(notificationToggleNotice("unsupported")).toEqual({
      text: "This browser does not support desktop notifications",
      tone: "warn",
    });
  });
});
