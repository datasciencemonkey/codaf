import type { A2UIComponentNode, A2UIEnvelope } from "../../a2ui/A2UISurface";
import type { ConversationView, TurnView } from "../views";
import type { ScenarioName, World } from "./scenarios.fake";

/**
 * The owner's one conversation in the fake (Floorplan S2, #210): seeded history per scenario,
 * the turn route, the turn stream and the `GET /api/conversation` pages.
 *
 * Ahead of today's backend (allowed only in `api/fake/`):
 * - the turn stream sends the contract's `turn` frames (the whole `TurnView`,
 *   shared/events.schema.json), with an `activity` step label, where the backend still sends
 *   `a2ui` envelopes and `end` (`api/conversation.ts` reads both);
 * - an agent turn names the runs it started (`run_ids`) and the approvals it raised
 *   (`approval_ids`); the backend sends empty lists until #206's follow-ups land.
 *
 * A reply streams in steps that land on `advance(ms)`, so tests and `autoAdvance` see the caret,
 * the step label and the elapsed timer before the reply is done.
 */

/** Surfaces per `GET /api/conversation` page: the backend's `CONVERSATION_PAGE`. */
export const CONVERSATION_PAGE = 25;

interface ReplyStep {
  /** Ms after the turn was sent. */
  at: number;
  update: Partial<TurnView>;
}

export interface FakeConversation {
  conversation_id: string | null;
  /** Every turn, oldest first: an owner turn, then the agent turn that answers it. */
  turns: TurnView[];
  /** The steps still to land, by agent turn id. */
  scripts: Record<string, { sentAt: number; steps: ReplyStep[] }>;
}

export const emptyConversation = (): FakeConversation => ({ conversation_id: null, turns: [], scripts: {} });

const OWNER_CONVERSATION = "conv_owner_fake";
const SEC = 1000;
const MIN = 60 * SEC;
const iso = (ms: number) => new Date(ms).toISOString();

function card(surfaceId: string, seq: number, title: string, children: A2UIComponentNode[]): A2UIEnvelope {
  return {
    envelope_seq: seq,
    surface_id: surfaceId,
    conversation_id: OWNER_CONVERSATION,
    message: {
      version: "1.0",
      updateComponents: { surfaceId, components: [{ id: "root", component: "Card", props: { title }, children }] },
    },
  };
}

const md = (id: string, text: string): A2UIComponentNode => ({ id, component: "Markdown", props: { text } });
const asSurface = (env: A2UIEnvelope) => env as unknown as TurnView["surface"];

export function turnPair(
  surfaceId: string,
  at: number,
  prompt: string,
  reply: A2UIComponentNode[],
  extra: Partial<TurnView> = {}
): TurnView[] {
  const common = { created_at: iso(at), activity: null, error: null, approval_ids: [], run_ids: [] };
  return [
    { ...common, turn_id: `${surfaceId}:owner`, role: "owner", text: prompt, surface: null, status: "done", started_at: null },
    {
      ...common,
      turn_id: surfaceId,
      role: "agent",
      text: null,
      surface: asSurface(card(surfaceId, 1, prompt, reply)),
      status: "done",
      started_at: iso(at),
      ...extra,
    },
  ];
}

const HISTORY_PROMPTS = [
  "validate acme/connector: check the User-Agent",
  "what did the last run on acme/mcp-server find?",
  "validate acme/share: the recipient token refresh",
  "which runs failed this week?",
  "summarise the evidence pack for PR #38",
];

/** The conversation a scenario starts with. */
export function seedConversation(name: ScenarioName, world: World): FakeConversation {
  const now = world.now;
  switch (name) {
    case "firstRun":
    case "connecting":
    case "githubHeld":
    case "githubNotSetUp":
    case "reuseSandbox":
    case "chatOpen":
    case "openTerminal":
    case "validations":
    case "validationWaits":
      return emptyConversation();
    case "runsInFlight":
    case "errors":
      return {
        ...emptyConversation(),
        conversation_id: OWNER_CONVERSATION,
        turns: [
          ...turnPair(
            "surf_f1",
            now - 12 * MIN,
            "validate acme/connector: check the User-Agent",
            [md("a", "I'd start one run in a Sandbox for **acme/connector**: check that every request sends the partner User-Agent.")],
            { run_ids: ["run_08conn"] }
          ),
          ...turnPair(
            "surf_f2",
            now - 4 * MIN,
            "also retry on 429, and pagination on the list endpoints",
            [md("a", "Two more runs are on the line: **retry on 429** and **pagination on list endpoints**.")],
            { run_ids: ["run_09conn", "run_10conn"] }
          ),
        ],
      };
    case "needsApproval":
    case "multiRepo":
    case "everySection":
    case "statusWeek":
      return {
        ...emptyConversation(),
        conversation_id: OWNER_CONVERSATION,
        turns: [
          // Decided minutes ago (`needsApproval`'s decisions): under its turn, the receipt
          ...(name === "needsApproval"
            ? turnPair(
                "surf_f2b",
                now - 6 * MIN,
                "validate acme/share: the recipient token refresh",
                [md("a", "One run for **acme/share**: the recipient token refresh.")],
                { approval_ids: ["proposal:2"] }
              )
            : []),
          ...turnPair(
            "surf_f3",
            now - 2 * MIN,
            "validate acme/share: validate the share",
            [md("a", "I'd start one run in a Sandbox for **acme/share**: validate the share end to end. Ready to start it?")],
            { approval_ids: ["proposal:3"] }
          ),
        ],
      };
    case "prShipped":
    case "archive":
      // A long history: more than one page, so scrolling up loads older turns
      return {
        ...emptyConversation(),
        conversation_id: OWNER_CONVERSATION,
        turns: Array.from({ length: CONVERSATION_PAGE + 6 }, (_, i) =>
          turnPair(
            `surf_h${String(i + 1).padStart(2, "0")}`,
            now - (CONVERSATION_PAGE + 6 - i) * 30 * MIN,
            `${HISTORY_PROMPTS[i % HISTORY_PROMPTS.length]} (${i + 1})`,
            [md("a", `Answer ${i + 1}: the run shipped its pull request with a PASS evidence pack.`)]
          )
        ).flat(),
      };
  }
}

/** `GET /api/conversation[?before=<agent turn id>]`: the newest page older than the cursor. */
export function conversationPage(world: World, before: string | null): ConversationView {
  const conv = world.conversation;
  const agentAt = conv.turns.flatMap((t, i) => (t.role === "agent" ? [i] : []));
  const end = before ? agentAt.findIndex((i) => conv.turns[i].turn_id === before) : agentAt.length;
  const pageAgents = agentAt.slice(Math.max(0, end - CONVERSATION_PAGE), Math.max(0, end));
  // Each agent turn is preceded by the owner turn it answers
  const from = pageAgents.length ? pageAgents[0] - 1 : 0;
  const turns = pageAgents.length ? conv.turns.slice(from, pageAgents[pageAgents.length - 1] + 1) : [];
  const inFlight = conv.turns.find((t) => t.role === "agent" && t.status === "streaming");
  return {
    conversation_id: conv.conversation_id,
    turns,
    older_cursor: end > CONVERSATION_PAGE ? conv.turns[pageAgents[0]].turn_id : null,
    in_flight_turn_id: inFlight?.turn_id ?? null,
  } satisfies ConversationView;
}

const WIDE_TABLE: A2UIComponentNode = {
  id: "tbl",
  component: "Table",
  props: {
    columns: ["Run", "Repo", "What it checks", "Agent", "Evidence"],
    rows: [
      ["08", "acme/connector", "check the User-Agent", "Claude Code", "PASS"],
      ["07", "acme/connector", "OAuth token refresh", "Claude Code", "PASS"],
      ["06", "acme/mcp-server", "MCP tool schema", "Codex", "WARN"],
      ["05", "acme/share", "validate the share", "Claude Code", "FAIL"],
    ],
  },
};

/** The steps a reply streams in, chosen by what the owner asked. */
function replyFor(world: World, surfaceId: string, prompt: string): ReplyStep[] {
  const title = prompt;
  const at = (seq: number, children: A2UIComponentNode[]) => ({ surface: asSurface(card(surfaceId, seq, title, children)) });
  const intro = md("intro", "Here is where every run stands.");
  if (/\b(table|compare|status)\b/i.test(prompt)) {
    return [
      { at: 0, update: { activity: "Reading the runs" } },
      { at: 1200, update: { activity: null, ...at(1, [intro]) } },
      { at: 2400, update: at(2, [intro, WIDE_TABLE]) },
      { at: 3000, update: { status: "done" } },
    ];
  }
  if (/\bdiff\b/i.test(prompt)) {
    const diff = { id: "diff", component: "DiffPreview", props: { path: "connector/http.py", diff: "@@ -12,3 +12,4 @@\n headers = base_headers()\n-headers['User-Agent'] = 'python-requests'\n+headers['User-Agent'] = PARTNER_USER_AGENT\n+headers['X-Partner'] = 'acme'" } };
    return [
      { at: 0, update: { activity: "Reading acme/connector" } },
      { at: 1500, update: { activity: null, ...at(1, [md("intro", "This is the change the run made:"), diff]) } },
      { at: 2000, update: { status: "done" } },
    ];
  }
  if (/^(how many|who|which partners|what's on)\b/i.test(prompt.trim())) return genieReply(surfaceId, title);
  const validate = /^validate\s+([\w.-]+\/[\w.-]+)\s*:\s*(.+)$/i.exec(prompt.trim());
  if (validate) {
    const [, repo, what] = validate;
    const approvalId = proposeRun(world, repo, what);
    return [
      { at: 0, update: { activity: `Reading ${repo}` } },
      { at: 1500, update: { activity: null, ...at(1, [md("a", `I'd start one run in a Sandbox for **${repo}**: ${what}.`)]) } },
      { at: 2500, update: { status: "done", approval_ids: [approvalId] } },
    ];
  }
  const first = md("p1", "Every run gets its own Sandbox, and nothing reaches GitHub until the checks pass.");
  return [
    { at: 0, update: {} },
    { at: 800, update: at(1, [first]) },
    { at: 1600, update: at(2, [first, md("p2", "Tell me a repo and what to check, as `validate org/repo: what to check`.")]) },
    { at: 2000, update: { status: "done" } },
  ];
}

/** PartyFact's own line before a Genie One answer (`agentbricks/prompt.py` `GENIE_PREAMBLE`). */
const GENIE_PREAMBLE = "I'm going to gather context from Genie before I answer your question.";

/**
 * A business question, as the agent routes it to Genie One (#272): its progress card leads with
 * PartyFact's line while Genie works, Genie's own card stands in once Genie answers, and the
 * final card leads with the line again (`agentbricks/agent.py` `_progress`, `_final_envelope`).
 */
function genieReply(surfaceId: string, title: string): ReplyStep[] {
  const answer = "12 partners validated a connector this quarter, 3 more than last quarter.";
  return [
    { at: 0, update: { activity: "Asking Genie" } },
    {
      at: 300,
      update: {
        surface: asSurface(
          card(surfaceId, 1, title, [
            { id: "stream-status", component: "Badge", props: { label: "Querying Genie One…", tone: "info" } },
            md("stream-md", GENIE_PREAMBLE),
          ])
        ),
      },
    },
    { at: 2500, update: { activity: null, surface: asSurface(card(surfaceId, 2, "Genie One", [md("genie-md", answer)])) } },
    {
      at: 3200,
      update: {
        status: "done",
        surface: asSurface(
          card(surfaceId, 3, "PartyFact", [md("genie-preamble-md", GENIE_PREAMBLE), md("final-narration-md", `Genie One says: ${answer}`)])
        ),
      },
    },
  ];
}

/** The agent proposes one run: a `proposed_run` waiting for the owner, as the backend queues one. */
function proposeRun(world: World, repo: string, what: string): string {
  let factory = world.factories.find((f) => f.config.repo === repo);
  if (!factory) {
    factory = {
      factory_id: repo.replace(/\W+/g, "-"),
      name: repo.split("/")[1],
      config_version: 1,
      config: { intent: what, repo, execution_target: "sandbox", harness: "claude" },
    };
    world.factories.push(factory);
  }
  const intakeId = (world.seq += 1);
  const issue = (world.seq += 1);
  world.attention.push({
    kind: "proposed_run",
    id: `proposal:${intakeId}`,
    intake_id: intakeId,
    factory_id: factory.factory_id,
    summary: `The agent wants to start one run on ${repo}`,
    tickets: [
      { issue_number: issue, title: what, body_hash: `sha256:${issue}`, paths: [], depends_on: [], est_usd: 0.8, approved: false, issue_url: `https://github.com/${repo}/issues/${issue}` },
    ],
    created_at: iso(world.now),
  });
  return `proposal:${intakeId}`;
}

/** `POST /api/a2ui/turn`: the owner's turn and a streaming agent turn, with its reply script. */
export function startTurn(world: World, prompt: string): { conversation_id: string; surface_id: string; stream_url: string } {
  const conv = world.conversation;
  conv.conversation_id ??= OWNER_CONVERSATION;
  const surfaceId = `surf_${(world.seq += 1)}`;
  const at = iso(world.now);
  const common = { created_at: at, activity: null, error: null, approval_ids: [], run_ids: [] };
  conv.turns.push(
    { ...common, turn_id: `${surfaceId}:owner`, role: "owner", text: prompt, surface: null, status: "done", started_at: null },
    { ...common, turn_id: surfaceId, role: "agent", text: null, surface: null, status: "streaming", started_at: at }
  );
  conv.scripts[surfaceId] = { sentAt: world.now, steps: replyFor(world, surfaceId, prompt) };
  stepConversation(world);
  return { conversation_id: conv.conversation_id, surface_id: surfaceId, stream_url: `/api/a2ui/stream/${surfaceId}` };
}

/** The agent turn with this id, or undefined. */
export function agentTurn(world: World, turnId: string): TurnView | undefined {
  return world.conversation.turns.find((t) => t.role === "agent" && t.turn_id === turnId);
}

/** Lands every reply step that is due; returns the agent turns that changed. */
export function stepConversation(world: World): TurnView[] {
  const changed: TurnView[] = [];
  for (const [turnId, script] of Object.entries(world.conversation.scripts)) {
    const turn = agentTurn(world, turnId);
    if (!turn) continue;
    let moved = false;
    while (script.steps.length && script.sentAt + script.steps[0].at <= world.now) {
      Object.assign(turn, script.steps.shift()!.update);
      moved = true;
    }
    if (moved) changed.push(turn);
    if (!script.steps.length) delete world.conversation.scripts[turnId];
  }
  return changed;
}

/** An approved proposal's runs, named on the agent turn that proposed them. */
export function linkProposalRuns(world: World, approvalId: string, runIds: string[]): void {
  for (const turn of world.conversation.turns) {
    if (turn.approval_ids.includes(approvalId)) turn.run_ids = [...turn.run_ids, ...runIds];
  }
}
