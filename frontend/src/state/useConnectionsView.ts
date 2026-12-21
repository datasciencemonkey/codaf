import { useCallback } from "react";
import type { ConnectionsView } from "../api/views";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * Both sign-ins as the contract states them (`GET /api/connections`, `ConnectionsView`): the
 * owner, the Databricks background sign-in, GitHub, missing tools and the link allow-list.
 * The device flows still start through the legacy routes (`useConnections`, `api.connections`).
 */
export function useConnectionsView(session: Session): ViewState<ConnectionsView> {
  const { api } = session;
  return useView(useCallback(() => api.views.getConnections(), [api]));
}
