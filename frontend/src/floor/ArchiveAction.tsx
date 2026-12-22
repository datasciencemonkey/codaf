import { useState, type ReactNode } from "react";
import type { RunView } from "../api/types";
import { bayLabel } from "./runsModel";
import "./archive.styles.css";

/**
 * Archive on the Floor (#266). A finished run's open bay offers Archive when the backend says
 * the whole attempt chain can go (`can_archive`); the chain goes together, so the button says
 * how many attempts it moves. Under Shipped, a quiet "Archive · N" link opens the Archive page.
 * A run whose chat is open is closed first (#316): the button says so, and asks while the worker
 * is mid-reply, as Close does.
 */

const attemptsOf = (run: RunView) => run.chain_run_ids?.length ?? 1;

export function ArchiveAction({
  run,
  onArchive,
  busy,
}: {
  run: RunView;
  onArchive?: (run: RunView) => void;
  busy?: boolean;
}) {
  const [asking, setAsking] = useState(false);
  if (!run.can_archive || !onArchive) return null;
  const n = bayLabel(run.seq);
  const attempts = attemptsOf(run);
  const others = attempts - 1;
  const open = run.chat?.state === "open";
  if (asking) {
    return (
      <span className="fp-chat-close fp-chat-confirm" role="group" aria-label={`Close run ${n}'s chat and archive it?`}>
        <span className="fp-chat-why">The worker is mid-reply. Archiving closes the chat first: that reply stops, and only what its last finished reply left goes to the PR.</span>
        <button type="button" className="fp-run-action" autoFocus onClick={() => setAsking(false)}>
          Keep chatting
        </button>
        <button
          type="button"
          className="fp-run-action"
          data-confirm=""
          onClick={() => {
            setAsking(false);
            onArchive(run);
          }}
        >
          Stop, close and archive
        </button>
      </span>
    );
  }
  const what = others ? `Archive all ${attempts} attempts` : "Archive";
  return (
    <button
      type="button"
      className="fp-run-action"
      aria-label={`${open ? `Close run ${n}'s chat and archive it` : `Archive run ${n}`}${others ? ` and its ${others === 1 ? "other attempt" : `${others} other attempts`}` : ""}`}
      // An open chat is closed first: while it can't be (Close says why), it can't be archived
      disabled={busy || (open && run.chat?.can_close === false)}
      onClick={() => (open && run.chat?.worker_busy ? setAsking(true) : onArchive(run))}
    >
      {open ? `Close chat and ${what.toLowerCase()}` : what}
    </button>
  );
}

/** An open bay's actions, side by side at the end of its foot (Cancel or Try again, Archive). */
export function DetailActions({ children }: { children: ReactNode }) {
  return <span className="fp-detail-actions">{children}</span>;
}

/** "Archive · N", only once something is archived; ⌘K reaches the page either way. */
export function ArchiveLink({ total, href }: { total: number | null | undefined; href: string }) {
  if (!total) return null;
  return (
    <p className="fp-archive-link-row">
      <a className="fp-archive-link" href={href}>
        {`Archive · ${total}`}
      </a>
    </p>
  );
}
