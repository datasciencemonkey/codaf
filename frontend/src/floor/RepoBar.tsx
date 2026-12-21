import { useEffect, useRef, useState } from "react";
import type { RepoSummary } from "../api/types";
import type { FloorGroup } from "./floorRoute";
import { repoChips } from "./runsModel";
import { MarkShape } from "./StateMark";
import "./runs.styles.css";

/**
 * The repo bar (Floorplan spec §2.3, D1): shown only when the runs span two or more repos.
 * "All" plus a chip per repo with its count of unfinished runs, in order of what needs the
 * owner, then what is working, then the latest activity; after five the rest fold into "+N
 * more". A repo that needs the owner carries the waiting ring in ink (Lava stays on the one next
 * action). The Group control is a native radio pair: Status (default) or Repo.
 */

function WaitingDot() {
  return (
    <svg className="fp-chip-dot" viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true" focusable="false">
      <MarkShape mark="waiting" />
    </svg>
  );
}

const unfinished = (r: RepoSummary) => r.needs_you + r.working;

function Chip({ repo, pressed, onSelect }: { repo: RepoSummary; pressed: boolean; onSelect(repo: string): void }) {
  const n = unfinished(repo);
  return (
    <button
      type="button"
      className="fp-chip"
      aria-pressed={pressed}
      aria-label={`${repo.repo}: ${n} unfinished${repo.needs_you > 0 ? ", needs you" : ""}`}
      onClick={() => onSelect(repo.repo)}
    >
      {repo.needs_you > 0 && <WaitingDot />}
      <span className="fp-chip-name">{repo.repo}</span>
      <span className="fp-chip-count" data-tick={`chip:${repo.repo}`}>
        {n}
      </span>
    </button>
  );
}

function MoreRepos({ repos, onSelect }: { repos: RepoSummary[]; onSelect(repo: string): void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  return (
    <div
      className="fp-chip-more"
      ref={box}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          // Closes the menu only, not a focused bay behind it
          e.preventDefault();
          e.stopPropagation();
          setOpen(false);
          box.current?.querySelector<HTMLButtonElement>(".fp-chip")?.focus();
        }
      }}
    >
      <button type="button" className="fp-chip" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {`+${repos.length} more`}
      </button>
      {open && (
        <ul className="fp-chip-menu">
          {repos.map((r) => (
            <li key={r.repo}>
              <Chip
                repo={r}
                pressed={false}
                onSelect={(repo) => {
                  setOpen(false);
                  onSelect(repo);
                }}
              />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function RepoBar({
  repos,
  selected,
  group,
  onSelect,
  onGroup,
}: {
  repos: RepoSummary[];
  selected: string | null;
  group: FloorGroup;
  onSelect(repo: string | null): void;
  onGroup(group: FloorGroup): void;
}) {
  const { visible, overflow } = repoChips(repos, selected);
  const total = repos.reduce((n, r) => n + unfinished(r), 0);
  return (
    <div className="fp-repobar" data-flip="repobar">
      <div className="fp-chips" role="group" aria-label="Show runs for">
        <button type="button" className="fp-chip" aria-pressed={selected === null} aria-label={`All repos: ${total} unfinished`} onClick={() => onSelect(null)}>
          <span className="fp-chip-name">All</span>
          <span className="fp-chip-count" data-tick="chip:">
            {total}
          </span>
        </button>
        {visible.map((r) => (
          <Chip key={r.repo} repo={r} pressed={selected === r.repo} onSelect={onSelect} />
        ))}
        {overflow.length > 0 && <MoreRepos repos={overflow} onSelect={onSelect} />}
      </div>
      <fieldset className="fp-group">
        <legend className="fp-label">Group</legend>
        {(["status", "repo"] as const).map((g) => (
          <label key={g} className="fp-group-opt">
            <input type="radio" name="floor-group" value={g} checked={group === g} onChange={() => onGroup(g)} />
            <span>{g === "status" ? "Status" : "Repo"}</span>
          </label>
        ))}
      </fieldset>
    </div>
  );
}
