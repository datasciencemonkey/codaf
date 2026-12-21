import { useCallback } from "react";
import type { ConversationView } from "../api/views";
import type { Session } from "./useSession";
import { useView, type ViewState } from "./useView";

/**
 * The owner's one conversation with the main agent (`GET /api/conversation`,
 * `ConversationView`, D3): the newest page of turns. Sending a turn and paging back
 * (`older_cursor`) arrive with the agent panel (S2); a turn is still sent through the legacy
 * route (`useAgentConversation`, `api.conversation.sendTurn`).
 */
export function useConversationView(session: Session): ViewState<ConversationView> {
  const { api } = session;
  return useView(useCallback(() => api.views.getConversation(), [api]));
}
