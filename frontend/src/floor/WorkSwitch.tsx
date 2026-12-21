import { useEffect, useId, useState } from "react";
import type { WorkerView } from "../api/types";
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
