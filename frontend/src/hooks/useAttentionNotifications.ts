import { useCallback, useEffect, useRef, useState } from "react";

/** localStorage key for the owner's opt-in. Kept in this `.ts` module, not a component. */
export const NOTIFICATIONS_STORAGE_KEY = "codaf-notifications-enabled";

/**
 * One thing a desktop notification may say. The caller builds the words from structured,
 * server-built fields only (`floor/floorNotices.ts`): agent prose never reaches the OS.
 */
export interface DesktopNotice {
  /** Stable for as long as the thing it names lasts; a key new since the last batch pings. */
  key: string;
  title: string;
  body: string;
  /** Pings at most once a session, even if it leaves the batch and comes back (a ship). */
  once?: boolean;
}

export interface AttentionNotificationsOptions<T extends DesktopNotice> {
  notices: readonly T[];
  /** The owner opted in (see `useNotificationPreference`). */
  enabled: boolean;
  /** Called when a notification is clicked, after the window is focused. */
  onOpen: (notice: T) => void;
  /** False until the first real batch has loaded; that batch seeds silently. Defaults to true. */
  ready?: boolean;
}

export type NotificationToggleOutcome = "enabled" | "disabled" | "denied" | "unsupported";

function canNotify(): boolean {
  return typeof Notification !== "undefined" && Notification.permission === "granted";
}

/**
 * Fires a native desktop notification for each notice that is new since the previous batch.
 * The first loaded batch only seeds what has been seen, so a page load never replays what was
 * already there, and later polls that return the same notices stay silent. A notice that leaves
 * and comes back pings again, unless it is `once`. Nothing pings while the tab has focus: the
 * owner is looking at the Floor. Seen keys are tracked even while disabled or focused, so
 * switching on, or looking away, replays nothing.
 */
export function useAttentionNotifications<T extends DesktopNotice>({
  notices,
  enabled,
  onOpen,
  ready = true,
}: AttentionNotificationsOptions<T>): void {
  const seenRef = useRef<Set<string> | null>(null);
  const onceRef = useRef(new Set<string>());
  const onOpenRef = useRef(onOpen);

  useEffect(() => {
    onOpenRef.current = onOpen;
  }, [onOpen]);

  useEffect(() => {
    if (seenRef.current === null && !ready) return;
    const current = new Map<string, T>();
    for (const n of notices) if (!current.has(n.key)) current.set(n.key, n);
    const previous = seenRef.current;
    seenRef.current = new Set(current.keys());
    const fresh = previous === null ? [] : [...current.values()].filter((n) => !previous.has(n.key) && !(n.once && onceRef.current.has(n.key)));
    for (const n of current.values()) if (n.once) onceRef.current.add(n.key);
    if (!enabled || !canNotify() || document.hasFocus()) return;

    for (const n of fresh) {
      try {
        const notification = new Notification(n.title, { body: n.body, tag: `partyfact:${n.key}` });
        notification.onclick = () => {
          window.focus();
          onOpenRef.current(n);
          notification.close();
        };
      } catch {
        // Chrome on Android only allows ServiceWorkerRegistration.showNotification(); a missed
        // ping must never break the live poll that feeds it
      }
    }
  }, [notices, enabled, ready]);
}

function readStoredOptIn(): boolean {
  try {
    return window.localStorage.getItem(NOTIFICATIONS_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

function storeOptIn(value: boolean): void {
  try {
    window.localStorage.setItem(NOTIFICATIONS_STORAGE_KEY, String(value));
  } catch {
    // Ignore storage failures
  }
}

/**
 * The owner's persisted opt-in. It reads as on only while the browser still grants permission,
 * so the switch never claims notifications are live after the site was blocked. Turning it on
 * asks for permission only when the browser has not decided yet, from the click itself (the
 * browser's prompt needs the owner's gesture).
 */
export function useNotificationPreference(): {
  enabled: boolean;
  toggle: () => Promise<NotificationToggleOutcome>;
} {
  const [stored, setStored] = useState(readStoredOptIn);
  const enabled = stored && canNotify();

  const toggle = useCallback(async (): Promise<NotificationToggleOutcome> => {
    if (enabled) {
      setStored(false);
      storeOptIn(false);
      return "disabled";
    }
    if (typeof Notification === "undefined") return "unsupported";
    let permission: NotificationPermission = Notification.permission;
    if (permission === "default") {
      try {
        permission = (await Notification.requestPermission()) ?? Notification.permission;
      } catch {
        permission = Notification.permission;
      }
    }
    if (permission !== "granted") return "denied";
    setStored(true);
    storeOptIn(true);
    return "enabled";
  }, [enabled]);

  return { enabled, toggle };
}

/** The switch's line after the owner flipped it (Agent sheet, Work). */
export function notificationToggleNotice(outcome: NotificationToggleOutcome): {
  text: string;
  tone: "ok" | "warn";
} {
  switch (outcome) {
    case "enabled":
      return {
        text: "On. PartyFact notifies you when a run needs you or ships, while this tab is in the background.",
        tone: "ok",
      };
    case "disabled":
      return { text: "Off.", tone: "ok" };
    case "denied":
      return {
        text: "Notifications are blocked for this site. Allow them in your browser's site settings, then try again.",
        tone: "warn",
      };
    case "unsupported":
      return { text: "This browser can't show desktop notifications.", tone: "warn" };
  }
}
