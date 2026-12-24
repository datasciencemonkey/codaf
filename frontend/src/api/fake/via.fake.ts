import type { WorkerMessageView } from "../types";

/**
 * Where a fake worker message or run proposal came in (#346): PartyFact's own routes, or its
 * `/mcp` with the name the MCP client gave itself (null when it sent none). The backend records
 * one on every message and proposal it writes; `null` is only for rows from before it did.
 */
export type CameIn = Pick<WorkerMessageView, "via" | "mcp_client">;

export const VIA_APP: CameIn = { via: "app", mcp_client: null };

export const viaMcp = (client: string | null = null): CameIn => ({ via: "mcp", mcp_client: client });
