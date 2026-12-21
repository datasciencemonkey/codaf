import type { A2UIComponentNode } from "../../a2ui/A2UISurface";
import type { ConversationView, EarlierConversationsView } from "../types";
import { conversationPage, emptyConversation, turnPair, type FakeConversation } from "./conversation.fake";
import { decidedProposal, type ScenarioName, type World } from "./scenarios.fake";

/**
 * New conversation and Earlier conversations (#303), as `backend/codaf/api/conversation.py` and
 * `GET /api/conversation/earlier[/{id}]` answer them: the current conversation is filed as an
 * earlier one (read-only) and an empty one takes its place; one with no messages yet is already
 * fresh, so nothing changes; a reply still being written is a 409 with the backend's words.
 */

type Body = Record<string, unknown>;
interface Answer {
  status: number;
  body?: unknown;
}
type EarlierRoute = [
  method: string,
  pattern: RegExp,
  handle: (m: RegExpMatchArray, body: Body, query: URLSearchParams) => Answer,
];

/** An earlier conversation: its turns as they were, and when New conversation replaced it. */
export interface FakeEarlier {
  conversation: FakeConversation;
  ended_at: string;
}

/** `api/conversation.py`'s `REPLY_IN_FLIGHT`. */
export const REPLY_IN_FLIGHT = "Wait for the agent's reply to finish, then start a new conversation.";
const TITLE_CHARS = 120;
const MIN = 60_000;
const HOUR = 60 * MIN;
const ok = (body: unknown): Answer => ({ status: 200, body });

/** The earlier conversations a scenario starts with: `prShipped` has two, the rest none. */
export function seedEarlier(name: ScenarioName, world: World): FakeEarlier[] {
  if (name !== "prShipped") return [];
  const now = world.now;
  const shippedRun = world.runs.find((r) => r.pr_url)?.run_id;
  const f = world.factories[0];
  // Approved a day and a half ago: past the 24 h list, so its receipt comes from the lookup
  if (f) world.decisions.push(decidedProposal(now, 7, 36 * HOUR, f, { issue_number: 7, title: "OAuth token refresh" }));
  const md = (text: string): A2UIComponentNode[] => [{ id: "a", component: "Markdown", props: { text } }];
  return [
    {
      ended_at: new Date(now - 30 * HOUR).toISOString(),
      conversation: {
        ...emptyConversation(),
        conversation_id: "conv_fake_e2",
        turns: [
          ...turnPair("surf_e21", now - 40 * HOUR, "validate acme/connector: OAuth token refresh", md("One run for **acme/connector**: the OAuth token refresh. Ready to start it?"), {
            approval_ids: ["proposal:7"],
          }),
          ...turnPair("surf_e22", now - 34 * HOUR, "how did that run go?", md("It shipped its pull request with a PASS evidence pack."), {
            run_ids: shippedRun ? [shippedRun] : [],
          }),
        ],
      },
    },
    {
      ended_at: new Date(now - 72 * HOUR).toISOString(),
      conversation: {
        ...emptyConversation(),
        conversation_id: "conv_fake_e1",
        turns: turnPair("surf_e11", now - 80 * HOUR, "which repos do I have?", md("Two: **acme/connector** and **acme/mcp-server**.")),
      },
    },
  ];
}

const title = (conv: FakeConversation) => {
  const words = (conv.turns.find((t) => t.role === "owner")?.text ?? "").split(/\s+/).join(" ").trim();
  return words.slice(0, TITLE_CHARS) || null;
};

/** `GET /api/conversation/earlier`: newest first, those with messages only. */
export function earlierList(world: World): EarlierConversationsView {
  const listed = (world.earlier ?? []).filter((e) => e.conversation.turns.length > 0);
  return {
    conversations: listed.slice(0, 50).map((e) => ({
      conversation_id: e.conversation.conversation_id ?? "",
      title: title(e.conversation),
      started_at: e.conversation.turns[0].created_at,
      ended_at: e.ended_at,
      turn_count: e.conversation.turns.filter((t) => t.role === "agent").length,
    })),
    total: listed.length,
  };
}

function startNew(world: World): Answer {
  const current = world.conversation;
  if (current.turns.some((t) => t.role === "agent" && t.status === "streaming")) {
    return { status: 409, body: { detail: REPLY_IN_FLIGHT } };
  }
  if (current.turns.length > 0) {
    world.earlier = [{ conversation: current, ended_at: new Date(world.now).toISOString() }, ...(world.earlier ?? [])];
    world.conversation = { ...emptyConversation(), conversation_id: `conv_fake_${(world.seq += 1)}` };
  }
  return ok(conversationPage(world, null));
}

export function earlierRoutes(world: World): EarlierRoute[] {
  return [
    ["POST", /^\/api\/conversation\/new$/, () => startNew(world)],
    ["GET", /^\/api\/conversation\/earlier$/, () => ok(earlierList(world))],
    [
      "GET",
      /^\/api\/conversation\/earlier\/([^/]+)$/,
      (m, _b, q) => {
        const found = world.earlier?.find((e) => e.conversation.conversation_id === decodeURIComponent(m[1]));
        if (!found || found.conversation.turns.length === 0) {
          return { status: 404, body: { detail: "No earlier conversation with that id" } };
        }
        return ok({ ...conversationPage({ ...world, conversation: found.conversation }, q.get("before")) } satisfies ConversationView);
      },
    ],
  ];
}
