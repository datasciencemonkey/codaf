import { enc, listOf, record, type Http, type Read, type Reply } from "./http";
import type {
  A2UIEnvelope,
  ConversationDetail,
  ConversationSummary,
  PromptMode,
  TurnReply,
  TurnView,
} from "./types";

/**
 * The mode every Floor turn is sent in. The Floor has no mode toggle (spec §2.5, §6.3): the
 * agent decides what a message is. Until Genie becomes the agent's tool on the backend, a turn
 * still has to name a mode, and plan_coding is the one that reaches the agent.
 */
export const FLOOR_TURN_MODE: PromptMode = "plan_coding";

/** An agent panel turn the backend accepted: the agent turn its reply lands on. */
export interface SentTurn {
  /** The reply's `TurnView.turn_id` (its A2UI surface); `streamTurn` follows it. */
  turnId: string;
  conversationId: string | null;
  /** The finished reply, when the backend answered at once (no main agent configured). */
  surface: A2UIEnvelope | null;
}

/** An A2UI envelope, or null: a turn's `surface` is untrusted until it has this shape. */
export function envelopeOf(value: unknown): A2UIEnvelope | null {
  const env = record(value);
  const message = record(env?.message);
  if (!env || !message || message.version !== "1.0") return null;
  if (typeof env.envelope_seq !== "number" || typeof env.surface_id !== "string") return null;
  const components = record(message.updateComponents)?.components;
  if (message.updateComponents !== undefined && !Array.isArray(components)) return null;
  return env as unknown as A2UIEnvelope;
}

function sentTurn(body: unknown): SentTurn | null {
  const b = record(body);
  if (typeof b?.surface_id === "string" && typeof b.stream_url === "string") {
    return {
      turnId: b.surface_id,
      conversationId: typeof b.conversation_id === "string" ? b.conversation_id : null,
      surface: null,
    };
  }
  const env = envelopeOf(body);
  return env ? { turnId: env.surface_id, conversationId: env.conversation_id ?? null, surface: env } : null;
}

/**
 * The chat with the main agent: saved threads, a turn and its A2UI stream, and surface events.
 * The contract replaces threads with one conversation per owner (`ConversationView`, D3); the
 * Floor's agent panel uses `sendOwnerTurn` and `streamTurn`, the workstation the rest.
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
  /**
   * The owner's message to their one conversation (`POST /api/a2ui/turn`, always
   * `FLOOR_TURN_MODE`, never a factory). A reply that is neither a 202 nor a card is an error.
   */
  sendOwnerTurn(text: string, conversationId: string | null, csrf: string): Promise<Reply<SentTurn>>;
  /**
   * Follows one agent turn as `TurnView` updates until it ends; returns the unsubscribe.
   * Today's backend streams `a2ui` envelopes then `end`; the contract's `turn` frame (the whole
   * `TurnView`, shared/events.schema.json) is passed through as it is. `end(true)` means the
   * stream dropped before the turn finished.
   */
  streamTurn(turnId: string, on: (update: Partial<TurnView>) => void, end: (dropped: boolean) => void): () => void;
}

const SEND_FAILED = "Couldn't send that. Try again.";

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
    async sendOwnerTurn(text, conversationId, csrf) {
      const reply = await http.write("POST", "/api/a2ui/turn", csrf, {
        mode: FLOOR_TURN_MODE,
        prompt: text,
        factory_id: null,
        conversation_id: conversationId,
      });
      if (!reply.ok) return reply;
      const sent = sentTurn(reply.data);
      return sent ? { ok: true, status: reply.status, data: sent } : { ok: false, status: reply.status, error: SEND_FAILED };
    },
    streamTurn(turnId, on, end) {
      const es = http.stream(`/api/a2ui/stream/${enc(turnId)}`);
      if (!es) {
        end(true);
        return () => {};
      }
      let seq = 0;
      let open = true;
      const finish = (dropped: boolean) => {
        if (!open) return;
        open = false;
        es.close();
        end(dropped);
      };
      const parse = (e: Event) => {
        try {
          return JSON.parse(String((e as MessageEvent).data)) as unknown;
        } catch {
          return null;
        }
      };
      es.addEventListener("a2ui", (e) => {
        const env = envelopeOf(parse(e));
        if (!open || !env || env.envelope_seq <= seq) return;
        seq = env.envelope_seq;
        on({ surface: env as unknown as TurnView["surface"], status: "streaming" });
      });
      es.addEventListener("turn", (e) => {
        const turn = record(parse(e));
        if (!open || !turn) return;
        on(turn as Partial<TurnView>);
        if (turn.status === "done" || turn.status === "error") finish(false);
      });
      es.addEventListener("end", () => {
        if (!open) return;
        on({ status: "done" });
        finish(false);
      });
      es.onerror = () => finish(true);
      return () => {
        open = false;
        es.close();
      };
    },
  };
}
