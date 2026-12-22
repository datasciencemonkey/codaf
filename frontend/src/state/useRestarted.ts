import { useSyncExternalStore } from "react";
import { useApi } from "../api/context";

/**
 * True once a write was refused even with a fresh CSRF token (`Http.restarted`, #336): the page's
 * session is from before a PartyFact restart, and only a reload gets a new one.
 */
export function useRestarted(): boolean {
  const { http } = useApi();
  return useSyncExternalStore(http.onRestarted, () => http.restarted);
}
