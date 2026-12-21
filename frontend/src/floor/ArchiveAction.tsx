import type { ReactNode } from "react";
import type { RunView } from "../api/types";
import { bayLabel } from "./runsModel";
import "./archive.styles.css";

/**
 * Archive on the Floor (#266). A finished run's open bay offers Archive when the backend says
 * the whole attempt chain can go (`can_archive`); the chain goes together, so the button says
 * how many attempts it moves. Under Shipped, a quiet "Archive · N" link opens the Archive page.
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
  if (!run.can_archive || !onArchive) return null;
  const n = bayLabel(run.seq);
  const attempts = attemptsOf(run);
  const others = attempts - 1;
  return (
    <button
      type="button"
      className="fp-run-action"
      aria-label={others ? `Archive run ${n} and its ${others === 1 ? "other attempt" : `${others} other attempts`}` : `Archive run ${n}`}
      disabled={busy}
      onClick={() => onArchive(run)}
    >
      {others ? `Archive all ${attempts} attempts` : "Archive"}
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
