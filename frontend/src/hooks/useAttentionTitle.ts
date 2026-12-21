import { useEffect } from "react";

/** Matches `<title>` in index.html. */
export const APP_TITLE = "PartyFact";

/** Informational cards that wait on nobody, so they never raise the `(N)` unread alarm. */
const NON_URGENT_KINDS: ReadonlySet<string> = new Set(["getting_started"]);

/** An item that really waits on the owner (the badge, the tab title and the Floor's Needs you). */
export function isUrgentAttention(item: { kind: string; recent?: boolean }): boolean {
  if (NON_URGENT_KINDS.has(item.kind)) return false;
  // The injection judge already acted on these, so a card is news only for the 24 h after its
  // results were recorded (`recent`, judged by the database clock). It stays listed for 7 days.
  if (item.kind === "injection") return item.recent === true;
  return true;
}

/**
 * Attention items that really wait on the owner. A brand-new workstation's Get started card is
 * guidance, not work, so it must not show as `(1)` in the tab title or the sidebar badge.
 */
export function countUrgentAttention(
  items: ReadonlyArray<{ kind: string; recent?: boolean }>
): number {
  return items.reduce((n, item) => (isUrgentAttention(item) ? n + 1 : n), 0);
}

/** `(N) PartyFact` while N items wait for the owner, the bare title otherwise. */
export function attentionTitle(pending: number): string {
  return pending > 0 ? `(${pending}) ${APP_TITLE}` : APP_TITLE;
}

/** Mirrors the Attention Queue count into the tab title so a pinned tab shows unread work. */
export function useAttentionTitle(pending: number): void {
  useEffect(() => {
    document.title = attentionTitle(pending);
    return () => {
      document.title = APP_TITLE;
    };
  }, [pending]);
}
