import { useEffect, useId, useState } from "react";
import type { WorkerView } from "../api/types";
import { notificationToggleNotice, type NotificationToggleOutcome } from "../hooks/useAttentionNotifications";
import { ago, workLine } from "./agentSheetText";

/**
 * "Pause new runs" (spec §2.7 Work): one switch and one line. The line's state is a live
 * region; the "Last check" time beside it ticks once a second while the sheet is open and is
 * not announced.
 */
export function WorkSwitch({ worker, busy, onToggle }: { worker: WorkerView; busy: boolean; onToggle(): void }) {
  const labelId = useId();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!worker.last_seen_at) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [worker.last_seen_at]);

  return (
    <>
      <div className="fp-switch-row">
        <span id={labelId}>Pause new runs</span>
        <button
          type="button"
          role="switch"
          aria-checked={worker.paused}
          aria-labelledby={labelId}
          aria-busy={busy || undefined}
          disabled={busy}
          className="fp-switch"
          onClick={onToggle}
        >
          <span className="fp-switch-knob" aria-hidden="true" />
        </button>
      </div>
      <p className="fp-muted">
        <span role="status">{workLine(worker)}</span>
        {worker.last_seen_at && <span> Last check {ago(worker.last_seen_at, now)}.</span>}
      </p>
    </>
  );
}

export interface NotificationsSwitch {
  /** On, and the browser still allows it (`useNotificationPreference`). */
  enabled: boolean;
  toggle(): Promise<NotificationToggleOutcome>;
}

/**
 * "Notify me" (spec §2.10, #260): desktop notifications when a run needs the owner or ships,
 * while the tab is in the background. The first switch-on asks the browser, from the click; a
 * blocked site or a browser without notifications says so instead of claiming they work.
 */
export function NotifySwitch({ notifications }: { notifications: NotificationsSwitch }) {
  const labelId = useId();
  const hintId = useId();
  const [said, setSaid] = useState<NotificationToggleOutcome | null>(null);
  const [busy, setBusy] = useState(false);
  const supported = typeof Notification !== "undefined";
  const blocked = supported && Notification.permission === "denied";
  // What the last flip said holds only while it is still true (a site blocked since reads off)
  const stale = (said === "enabled" && !notifications.enabled) || (said === "disabled" && notifications.enabled);
  const current: NotificationToggleOutcome | null = !supported ? "unsupported" : blocked ? "denied" : null;
  const shown = said !== null && !stale ? said : current;
  const line = shown ? notificationToggleNotice(shown) : null;
  const flip = async () => {
    setBusy(true);
    try {
      setSaid(await notifications.toggle());
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="fp-switch-row">
        <span id={labelId}>Notify me</span>
        <button
          type="button"
          role="switch"
          aria-checked={notifications.enabled}
          aria-labelledby={labelId}
          aria-describedby={hintId}
          aria-busy={busy || undefined}
          disabled={busy || !supported}
          className="fp-switch"
          onClick={() => void flip()}
        >
          <span className="fp-switch-knob" aria-hidden="true" />
        </button>
      </div>
      <p className="fp-muted" id={hintId}>
        A desktop notification when a run needs you or ships, while PartyFact is in the background.
      </p>
      <p className="fp-sheet-said" role="status" data-tone={line?.tone}>
        {line?.text}
      </p>
    </>
  );
}
