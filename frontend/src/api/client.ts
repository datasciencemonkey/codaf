import { createAttentionApi, type AttentionApi } from "./attention";
import { createConnectionsApi, type ConnectionsApi } from "./connections";
import { createConversationApi, type ConversationApi } from "./conversation";
import { createHttp, liveTransport, type Http, type Transport } from "./http";
import { createPreferencesApi, type PreferencesApi } from "./preferences";
import { createRunsApi, type RunsApi } from "./runs";
import { createRunTerminalApi, type RunTerminalApi } from "./runTerminal";
import { createSandboxesApi, type SandboxesApi } from "./sandboxes";
import { createSessionApi, type SessionApi } from "./session";
import { createSkillsApi, type SkillsApi } from "./skills";
import { createTerminalApi, type TerminalApi } from "./terminal";
import { createViewsApi, type ViewsApi } from "./views";

/**
 * The whole backend as the frontend sees it (Floorplan spec §7.1): one object, grouped by
 * resource. `views` is the Floorplan contract (generated types, `views.ts`) the Floor reads;
 * the rest are the legacy routes every write still uses (`types.ts`).
 * `createHttpApi` builds it on a transport: the real network by default, or the in-memory fake
 * (`fake/`) in development and tests.
 */
export interface PartyFactApi {
  readonly http: Http;
  views: ViewsApi;
  session: SessionApi;
  runs: RunsApi;
  attention: AttentionApi;
  connections: ConnectionsApi;
  conversation: ConversationApi;
  preferences: PreferencesApi;
  /** The Sandbox setting and the owner's reusable Sandboxes (#290). */
  sandboxes: SandboxesApi;
  terminal: TerminalApi;
  /** Open terminal on a run (#349): its worker pane, view-only, over the relay's WebSocket. */
  runTerminal: RunTerminalApi;
  /** The Skills transport for a session whose CSRF token `csrf()` returns. */
  skills(csrf: () => string): SkillsApi;
}

export function createHttpApi(transport: Transport = liveTransport): PartyFactApi {
  const http = createHttp(transport);
  return {
    http,
    views: createViewsApi(http),
    session: createSessionApi(http),
    runs: createRunsApi(http),
    attention: createAttentionApi(http),
    connections: createConnectionsApi(http),
    conversation: createConversationApi(http),
    preferences: createPreferencesApi(http),
    sandboxes: createSandboxesApi(http),
    terminal: createTerminalApi(http),
    runTerminal: createRunTerminalApi(http),
    skills: (csrf) => createSkillsApi(http, csrf),
  };
}
