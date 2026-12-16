import { useEffect } from "react";

/** Matches `<title>` in index.html. */
export const APP_TITLE = "CoDAF — CoDA Factory";

/** Informational cards that wait on nobody, so they never raise the `(N)` unread alarm. */
const NON_URGENT_KINDS: ReadonlySet<string> = new Set(["getting_started"]);

/**
 * Attention items that really wait on the owner. A brand-new workstation's Get started card is
 * guidance, not work, so it must not show as `(1)` in the tab title or the sidebar badge.
 */
export function countUrgentAttention(items: ReadonlyArray<{ kind: string }>): number {
  return items.reduce((n, item) => (NON_URGENT_KINDS.has(item.kind) ? n : n + 1), 0);
}

/** `(N) CoDAF — CoDA Factory` while N items wait for the owner, the bare title otherwise. */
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
