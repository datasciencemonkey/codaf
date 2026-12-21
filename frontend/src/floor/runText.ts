/**
 * A run's relative times (Floorplan spec §3.2: moved out of the old `RunsPanel` in S9). The
 * workstation's transcript readers went once the focused bay read the contract run stream (#255).
 */

/** "just now", "5m ago", "3h ago", "2d ago"; `null` for a missing or unparseable timestamp. */
export function formatRelativeTime(iso: string | null | undefined, now: number): string | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return null;
  const seconds = Math.max(0, Math.floor((now - at) / 1000));
  if (seconds < 45) return "just now";
  if (seconds < 3600) return `${Math.max(1, Math.floor(seconds / 60))}m ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86_400)}d ago`;
}
