import { useEffect } from "react";

/** Matches `<title>` in index.html. */
export const APP_TITLE = "PartyFact";

/** `(N) PartyFact` while N items wait for the owner, the bare title otherwise. */
export function attentionTitle(pending: number): string {
  return pending > 0 ? `(${pending}) ${APP_TITLE}` : APP_TITLE;
}

/** Mirrors what waits on the owner into the tab title, so a pinned tab shows unread work. */
export function useAttentionTitle(pending: number): void {
  useEffect(() => {
    document.title = attentionTitle(pending);
    return () => {
      document.title = APP_TITLE;
    };
  }, [pending]);
}
