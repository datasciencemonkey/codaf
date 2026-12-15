import { useEffect } from "react";

/** Matches `<title>` in index.html. */
export const APP_TITLE = "CoDAF — CoDA Factory";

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
