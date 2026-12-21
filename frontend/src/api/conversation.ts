import { enc, listOf, type Http, type Read, type Reply } from "./http";
import type { A2UIEnvelope, ConversationDetail, ConversationSummary, PromptMode, TurnReply } from "./types";

/**
 * The chat with the main agent: saved threads, a turn and its A2UI stream, and surface events.
 * The contract replaces threads with one conversation per owner (`ConversationView`, D3).
 */
export interface ConversationApi {
  list(): Promise<Read<ConversationSummary[]>>;
  /** One thread; a 404 means it no longer exists. */
  get(conversationId: string): Promise<Read<ConversationDetail>>;
  sendTurn(
    turn: {
      mode: PromptMode;
      prompt: string;
      factory_id: string | null;
      conversation_id: string | null;
    },
    csrf: string
  ): Promise<Reply<TurnReply>>;
  /** The live `a2ui` frames of a 202 turn, or null where the browser has no EventSource. */
  openTurnStream(streamUrl: string): EventSource | null;
  /** A catalog action on a rendered surface, bound to the envelope the owner saw. */
  sendSurfaceEvent(
    envelope: A2UIEnvelope,
    action: string,
    payload: Record<string, unknown>,
    csrf: string
  ): Promise<Reply<unknown>>;
}

export function createConversationApi(http: Http): ConversationApi {
  return {
    list: () => http.read("/api/a2ui/conversations", (b) => listOf<ConversationSummary>(b, "conversations")),
    get: (conversationId) =>
      http.read(`/api/a2ui/conversations/${enc(conversationId)}`, (b) => b as ConversationDetail),
    sendTurn: (turn, csrf) => http.write<TurnReply>("POST", "/api/a2ui/turn", csrf, turn),
    openTurnStream: (streamUrl) => http.stream(streamUrl),
    sendSurfaceEvent: (envelope, action, payload, csrf) =>
      http.write("POST", "/api/a2ui/event", csrf, {
        surface_id: envelope.surface_id,
        expected_seq: envelope.envelope_seq,
        action,
        payload,
      }),
  };
}
