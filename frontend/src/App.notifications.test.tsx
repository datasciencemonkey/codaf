import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { AttentionItem } from "./components/AttentionQueue";
import { NOTIFICATIONS_STORAGE_KEY } from "./hooks/useAttentionNotifications";

// Issue #113: a truthful urgent count, and opt-in desktop notifications for new urgent work.

const GETTING_STARTED: AttentionItem = {
  kind: "getting_started",
  id: "getting_started",
  github_signed_in: false,
  summary: "No factories yet. Ask Genie about your data, plan a coding task, or register a factory.",
};

const question = (id: string): AttentionItem => ({
  kind: "awaiting_input",
  id,
  run_id: id,
  factory_id: "codaf-demo",
  issue_number: 7,
  question: `Should ${id} retry the readiness probe?`,
});

const needsHuman: AttentionItem = {
  kind: "needs_human",
  id: "run-b",
  run_id: "run-b",
  factory_id: "codaf-demo",
  issue_number: 8,
  summary: "Tests flaky after 3 attempts <b>see log</b>",
};

class FakeNotification {
  static permission: NotificationPermission = "default";
  static requestPermission = vi.fn(async (): Promise<NotificationPermission> => "granted");
  static instances: FakeNotification[] = [];

  onclick: ((ev: Event) => void) | null = null;
  close = vi.fn();

  constructor(
    public title: string,
    public options: NotificationOptions = {}
  ) {
    FakeNotification.instances.push(this);
  }
}

function attentionBadge(): string {
  const nav = screen.getByRole("button", { name: /Attention Queue/ });
  return nav.querySelector(".codaf-nav-count")?.textContent ?? "";
}

function bell(): HTMLButtonElement {
  return screen.getByTestId("notifications-toggle") as HTMLButtonElement;
}

function resetNotifications(permission: NotificationPermission) {
  FakeNotification.permission = permission;
  FakeNotification.instances = [];
  FakeNotification.requestPermission = vi.fn(async (): Promise<NotificationPermission> => {
    FakeNotification.permission = "granted";
    return "granted";
  });
  vi.stubGlobal("Notification", FakeNotification);
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "#");
  window.localStorage.clear();
  document.title = "";
  delete (document as unknown as Record<string, unknown>).visibilityState;
});

describe("urgent attention count (#113)", () => {
  it("shows 0 and the plain tab title on a brand-new workstation with only the Get started card", () => {
    render(<App initialAttention={[GETTING_STARTED]} initialPreferences={[]} />);
    expect(screen.getByText("Get started")).toBeTruthy();
    expect(attentionBadge()).toBe("0");
    expect(document.title).toBe("CoDAF — CoDA Factory");
  });

  it("still counts real work that waits on the owner alongside the Get started card", () => {
    render(<App initialAttention={[GETTING_STARTED, question("run-a")]} initialPreferences={[]} />);
    expect(attentionBadge()).toBe("1");
    expect(document.title).toBe("(1) CoDAF — CoDA Factory");
  });
});

describe("notifications Bell toggle (#113)", () => {
  it("sits at the end of the topbar actions, muted until the owner opts in", () => {
    render(<App initialAttention={[]} initialPreferences={[]} />);
    const button = bell();
    expect(button.closest(".codaf-topbar-actions")).toBeTruthy();
    expect(button.parentElement?.lastElementChild).toBe(button);
    expect(button.classList.contains("btn-icon")).toBe(true);
    expect(button.getAttribute("aria-label")).toBe("Desktop notifications");
    expect(button.getAttribute("aria-pressed")).toBe("false");
    expect(button.title).toMatch(/desktop notification/i);
  });

  it("asks for permission, switches on, remembers it and switches off again", async () => {
    resetNotifications("default");
    render(<App initialAttention={[]} initialPreferences={[]} />);

    await act(async () => {
      fireEvent.click(bell());
    });
    expect(FakeNotification.requestPermission).toHaveBeenCalledTimes(1);
    expect(bell().getAttribute("aria-pressed")).toBe("true");
    expect(window.localStorage.getItem(NOTIFICATIONS_STORAGE_KEY)).toBe("true");
    expect(screen.getByTestId("action-banner").textContent).toMatch(/Desktop notifications on/);

    await act(async () => {
      fireEvent.click(bell());
    });
    expect(bell().getAttribute("aria-pressed")).toBe("false");
    expect(window.localStorage.getItem(NOTIFICATIONS_STORAGE_KEY)).toBe("false");
    expect(screen.getByTestId("action-banner").textContent).toMatch(/Desktop notifications off/);
  });

  it("explains a blocked site calmly instead of switching on", async () => {
    resetNotifications("denied");
    render(<App initialAttention={[]} initialPreferences={[]} />);
    await act(async () => {
      fireEvent.click(bell());
    });
    expect(FakeNotification.requestPermission).not.toHaveBeenCalled();
    expect(bell().getAttribute("aria-pressed")).toBe("false");
    const banner = screen.getByTestId("action-banner");
    expect(banner.dataset.tone).toBe("warn");
    expect(banner.textContent).toMatch(/blocked for this site/);
  });

  it("explains a browser without the Notification API", async () => {
    vi.stubGlobal("Notification", undefined);
    render(<App initialAttention={[]} initialPreferences={[]} />);
    await act(async () => {
      fireEvent.click(bell());
    });
    expect(bell().getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByTestId("action-banner").textContent).toBe(
      "This browser does not support desktop notifications"
    );
  });
});

describe("live desktop notifications (#113)", () => {
  interface FakeResponse {
    ok: boolean;
    status: number;
    json: () => Promise<unknown>;
  }
  let serverAttention: AttentionItem[];
  let requested: string[];
  let visibility: DocumentVisibilityState;

  const respond = (body: unknown): Promise<FakeResponse> =>
    Promise.resolve({ ok: true, status: 200, json: async () => body });

  async function advance(ms: number) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  }

  beforeEach(() => {
    vi.useFakeTimers();
    resetNotifications("granted");
    serverAttention = [question("run-a")];
    requested = [];
    visibility = "visible";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        requested.push(url);
        if (url === "/api/me") return respond({ csrf_token: "csrf", dev_mode: true });
        if (url === "/api/auth/status") return respond({ auth_state: "RUNNING" });
        if (url === "/api/attention") return respond({ items: serverAttention, worker_paused: false });
        if (url === "/api/runs") return respond({ runs: [] });
        if (url === "/api/worker/status") return respond({ paused: false });
        return respond({});
      })
    );
  });

  it("pings once for new urgent work after load and opens the queue on click", async () => {
    window.localStorage.setItem(NOTIFICATIONS_STORAGE_KEY, "true");
    window.history.replaceState(null, "", "#workspace");
    const focus = vi.spyOn(window, "focus").mockImplementation(() => undefined);
    render(<App />);
    await advance(50);
    expect(bell().getAttribute("aria-pressed")).toBe("true");
    // The question was already queued when the page loaded
    expect(FakeNotification.instances).toHaveLength(0);

    serverAttention = [question("run-a"), needsHuman];
    await advance(15_000);
    expect(FakeNotification.instances).toHaveLength(1);
    const toast = FakeNotification.instances[0];
    expect(toast.title).toBe("CoDAF — Run needs human review");
    expect(toast.options.body).toBe(
      "codaf-demo #8 stopped and needs your review in the Attention Queue."
    );

    // The next poll returns the same queue: no repeat
    await advance(15_000);
    expect(FakeNotification.instances).toHaveLength(1);

    act(() => toast.onclick?.(new Event("click")));
    expect(focus).toHaveBeenCalled();
    expect(toast.close).toHaveBeenCalled();
    expect(window.location.hash).toBe("#attention");
    expect(screen.getByRole("heading", { level: 2, name: "Attention Queue (2)" })).toBeTruthy();
  });

  it("keeps polling a hidden tab only while notifications are on", async () => {
    render(<App />);
    await advance(50);

    // Off: a hidden tab makes zero requests, as before
    act(() => {
      visibility = "hidden";
      document.dispatchEvent(new Event("visibilitychange"));
    });
    requested = [];
    await advance(60_000);
    expect(requested).toEqual([]);

    await act(async () => {
      fireEvent.click(bell());
    });
    expect(bell().getAttribute("aria-pressed")).toBe("true");
    serverAttention = [{ kind: "stale_heartbeat", id: "heartbeat:w1", age_seconds: 600 }, question("run-a")];
    await advance(15_000);
    expect(requested).toContain("/api/attention");
    expect(FakeNotification.instances.map((n) => n.title)).toEqual(["CoDAF — Worker offline"]);
  });
});
