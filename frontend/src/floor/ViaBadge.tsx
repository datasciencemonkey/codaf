import type { WorkerMessageView } from "../api/types";
import "./via.styles.css";

/**
 * "via MCP" (#346): a worker message or run proposal that came in through PartyFact's `/mcp`,
 * from an MCP client calling as the owner, says so, with the name the client gave itself. A
 * route, not proof of who acted (`project-knowhow/via-mcp-346.md`): the app's own route, or a
 * row from before PartyFact kept it, shows nothing, and never reads as "verified".
 */

type CameIn = Pick<WorkerMessageView, "via" | "mcp_client">;

/** Shorter than the backend's 64 (`MCP_CLIENT_CHARS`): the badge stays one quiet line. */
const CLIENT_CHARS = 24;

/**
 * The client's self-reported name as one line of text: control and invisible formatting
 * characters (Unicode `C*`, as the backend cleans it) are spaces, whitespace is folded, and it
 * is clipped by code point. Null when nothing is left.
 */
export function clientName(raw: string | null): { shown: string; whole: string } | null {
  const whole = (raw ?? "").replace(/\p{C}/gu, " ").replace(/\s+/g, " ").trim();
  if (!whole) return null;
  const chars = Array.from(whole);
  const shown = chars.length > CLIENT_CHARS ? `${chars.slice(0, CLIENT_CHARS - 1).join("").trimEnd()}…` : whole;
  return { shown, whole };
}

export function ViaBadge({ via, mcp_client }: CameIn) {
  if (via !== "mcp") return null;
  const client = clientName(mcp_client);
  // FSI and PDI isolate the name in the tooltip as the bdi does on the page
  const named = client ? ` It calls itself ⁨${client.whole}⁩; that name isn't verified.` : "";
  return (
    <span className="fp-via" title={`Came in through PartyFact's MCP server, from an MCP client acting as you.${named}`}>
      via MCP
      {client && (
        <>
          {" · "}
          <bdi>{client.shown}</bdi>
        </>
      )}
    </span>
  );
}
