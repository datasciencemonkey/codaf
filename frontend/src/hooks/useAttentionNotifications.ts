import { useCallback, useEffect, useRef, useState } from "react";

/** localStorage key for the owner's opt-in. Kept in this `.ts` module, not a component. */
export const NOTIFICATIONS_STORAGE_KEY = "codaf-notifications-enabled";

/** The structured, server-built fields a notification may quote. Agent prose is never read. */
export interface NotifiableAttentionItem {
  kind: string;
  id: string;
  run_id?: string;
  factory_id?: string;
  issue_number?: number;
  attempt?: number;
  age_seconds?: number;
}

export interface AttentionNotificationsOptions {
  items: ReadonlyArray<NotifiableAttentionItem>;
  /** The owner opted in (see `useNotificationPreference`). */
  enabled: boolean;
  /** Called when a notification is clicked, after the window is focused. */
  onFocusAttention: () => void;
  /** False until the first real batch has loaded; that batch seeds silently. Defaults to true. */
  ready?: boolean;
}

export type NotificationToggleOutcome = "enabled" | "disabled" | "denied" | "unsupported";

/**
 * Dedup key for the urgent kinds, null for everything else. An offline worker is one
 * condition however many worker ids report it, so it pings once until it recovers.
 */
export function attentionNotificationKey(item: NotifiableAttentionItem): string | null {
  switch (item.kind) {
    case "awaiting_input":
    case "needs_human":
    case "failed":
      return `${item.kind}:${item.id}`;
    case "stale_heartbeat":
      return "stale_heartbeat";
    default:
      return null;
  }
}

/** Strips markup characters and control codes and caps the length of an identifier. */
function plain(value: string): string {
  return value
    .replace(/[\u0000-\u001f\u007f<>]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 64);
}

/** `codaf-demo #7`, else `Run run-a`, else `A run`. */
function subject(item: NotifiableAttentionItem): string {
  const factory = item.factory_id ? plain(item.factory_id) : "";
  if (factory) {
    return Number.isInteger(item.issue_number) ? `${factory} #${item.issue_number}` : factory;
  }
  const run = item.run_id ? plain(item.run_id) : "";
  return run ? `Run ${run}` : "A run";
}

/** Mirrors `_humanize_age` in backend/codaf/api/attention.py. */
function formatAge(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 2 * 3600) return `${Math.floor(s / 60)} min`;
  if (s < 2 * 86400) return `${Math.floor(s / 3600)} h`;
  return `${Math.floor(s / 86400)} days`;
}

/**
 * Plain-text copy for an OS notification, built only from structured fields. Questions and
 * summaries are untrusted agent output (and may carry pasted secrets), so they stay inside
 * the app's Untrusted Agent Question banner and never reach the notification centre.
 */
export function describeAttentionNotification(
  item: NotifiableAttentionItem
): { title: string; body: string } | null {
  const where = subject(item);
  switch (item.kind) {
    case "awaiting_input":
      return {
        title: "PartyFact — Agent question needs your answer",
        body: `${where} is waiting for your answer in the Attention Queue.`,
      };
    case "needs_human":
      return {
        title: "PartyFact — Run needs human review",
        body: `${where} stopped and needs your review in the Attention Queue.`,
      };
    case "failed": {
      const attempt =
        Number.isInteger(item.attempt) && (item.attempt ?? 0) > 0 ? ` on attempt ${item.attempt}` : "";
      return {
        title: "PartyFact — Run failed",
        body: `${where} failed${attempt}. Inspect or retry it in the Attention Queue.`,
      };
    }
    case "stale_heartbeat":
      return {
        title: "PartyFact — Worker offline",
        body:
          typeof item.age_seconds === "number" && Number.isFinite(item.age_seconds)
            ? `The factory worker heartbeat is ${formatAge(item.age_seconds)} old — queued runs will not start.`
            : "The factory worker stopped reporting — queued runs will not start.",
      };
    default:
      return null;
  }
}

function canNotify(): boolean {
  return typeof Notification !== "undefined" && Notification.permission === "granted";
}

/**
 * Fires a native desktop notification for each urgent item (`awaiting_input`, `needs_human`,
 * `failed`, `stale_heartbeat`) that is new since the previous batch. The first loaded batch
 * only seeds what has been seen, so a page load never replays the queue, and later polls that
 * return the same items stay silent. An item that leaves the queue and comes back pings again.
 * Seen keys are tracked even while disabled, so switching on does not replay the queue either.
 */
export function useAttentionNotifications({
  items,
  enabled,
  onFocusAttention,
  ready = true,
}: AttentionNotificationsOptions): void {
  const seenRef = useRef<Set<string> | null>(null);
  const onFocusRef = useRef(onFocusAttention);

  useEffect(() => {
    onFocusRef.current = onFocusAttention;
  }, [onFocusAttention]);

  useEffect(() => {
    if (seenRef.current === null && !ready) return;
    const current = new Map<string, NotifiableAttentionItem>();
    for (const item of items) {
      const key = attentionNotificationKey(item);
      if (key !== null && !current.has(key)) current.set(key, item);
    }
    const previous = seenRef.current;
    seenRef.current = new Set(current.keys());
    if (previous === null || !enabled || !canNotify()) return;

    for (const [key, item] of current) {
      if (previous.has(key)) continue;
      const copy = describeAttentionNotification(item);
      if (!copy) continue;
      try {
        const notification = new Notification(copy.title, { body: copy.body, tag: `codaf:${key}` });
        notification.onclick = () => {
          window.focus();
          onFocusRef.current();
          notification.close();
        };
      } catch {
        // Chrome on Android only allows ServiceWorkerRegistration.showNotification(); a missed
        // ping must never break the live poll that feeds the queue
      }
    }
  }, [items, enabled, ready]);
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
 * so the toggle never claims notifications are live after the site was blocked. Turning it on
 * asks for permission only when the browser has not decided yet.
 */
export function useNotificationPreference(): {
  enabled: boolean;
  toggle: () => Promise<NotificationToggleOutcome>;
} {
  const [enabled, setEnabled] = useState(() => readStoredOptIn() && canNotify());

  const toggle = useCallback(async (): Promise<NotificationToggleOutcome> => {
    if (enabled) {
      setEnabled(false);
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
    setEnabled(true);
    storeOptIn(true);
    return "enabled";
  }, [enabled]);

  return { enabled, toggle };
}

/** A calm, plain-English notice for the outcome of a Bell click. */
export function notificationToggleNotice(outcome: NotificationToggleOutcome): {
  text: string;
  tone: "ok" | "warn";
} {
  switch (outcome) {
    case "enabled":
      return {
        text: "Desktop notifications on — PartyFact pings you when a run needs you or the worker goes offline",
        tone: "ok",
      };
    case "disabled":
      return { text: "Desktop notifications off", tone: "ok" };
    case "denied":
      return {
        text: "Notifications are blocked for this site. Allow them in your browser's site settings, then try again.",
        tone: "warn",
      };
    case "unsupported":
      return { text: "This browser does not support desktop notifications", tone: "warn" };
  }
}
