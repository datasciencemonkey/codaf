import type { WorkerMessageView } from "../api/types";
import { AgentText } from "./AgentText";
import "./via.styles.css";

/**
 * "via MCP" (#346): a worker message or run proposal that came in through PartyFact's `/mcp`,
 * from an MCP client calling as the owner, says so, with the name the client gave itself. A
 * route, not proof of who acted (`project-knowhow/via-mcp-346.md`): the app's own route, or a
 * row from before PartyFact kept it, shows nothing, and never reads as "verified".
 *
 * The name is the client's own words, so (AGENTS.md invariant 9) the caller puts the badge
 * behind the quotation rule, under the "Agent-written text" tag.
 */

type CameIn = Pick<WorkerMessageView, "via" | "mcp_client">;

/** Shorter than the backend's 64 (`MCP_CLIENT_CHARS`): the badge stays one quiet line. */
const CLIENT_CHARS = 24;

/** The client's self-reported name on one line, clipped by code point; null when blank. */
export function clientName(raw: string | null): string | null {
  const name = (raw ?? "").replace(/\s+/g, " ").trim();
  if (!name) return null;
  const chars = Array.from(name);
  return chars.length > CLIENT_CHARS ? `${chars.slice(0, CLIENT_CHARS - 1).join("").trimEnd()}\u2026` : name;
}

export function ViaBadge({ via, mcp_client }: CameIn) {
  if (via !== "mcp") return null;
  const client = clientName(mcp_client);
  return (
    <span className="fp-via">
      via MCP
      {client && (
        <>
          {" \u00b7 "}
          {/* A text node with any hidden character shown, isolated from the words around it */}
          <bdi>
            <AgentText text={client} />
          </bdi>
        </>
      )}
    </span>
  );
}
