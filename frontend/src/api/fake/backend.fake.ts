import type { Transport } from "../http";
import type { ApprovalView, AttentionItem } from "../types";
import {
  agentTurn,
  conversationPage,
  linkProposalRuns,
  seedConversation,
  startTurn,
  stepConversation,
} from "./conversation.fake";
import { askOwner, firstSessionScript, holdForOwner } from "./firstSession.fake";
import { FAKE_CODE_TTL, FAKE_CODES, seedWorld, type FakeRun, type ScenarioName, type World } from "./scenarios.fake";
import { agentRoutes, agentView } from "./agent.fake";
import { archiveRoutes } from "./archive.fake";
import { chatBacklog, chatLive, chatRoutes, stepChats, type ChatSend } from "./chat.fake";
import { sandboxRoutes } from "./sandboxes.fake";
import { fakeRelay, type FakeTerminalSocket } from "./terminal.fake";
import { earlierRoutes, seedEarlier } from "./earlier.fake";
import { stepValidations, validationRoutes } from "./validations.fake";
import { approvalLookup, approvalsView, connectionsView, floorStatsView, runsView, runView, signInHolds } from "./views.fake";

/**
 * An in-memory PartyFact backend behind the `Transport` seam (Floorplan spec §7.3, #201).
 *
 * It answers today's routes from a `World` seeded by a scenario. It is deterministic: the
 * world moves only when `advance(ms)` is called or a write is made. Writes check the CSRF
 * header like the real middleware, so a client that forgets it fails here too.
 */
export interface FakeBackend {
  readonly scenario: ScenarioName;
  readonly transport: Transport;
  /** The live world, for tests to inspect. */
  readonly world: World;
  /** Every request as "METHOD /path", oldest first. */
  readonly requests: string[];
  /** Open terminal's sockets (#349), oldest first, open or closed. */
  readonly terminals: FakeTerminalSocket[];
  /** Move the clock: run scripts step, streams emit, sign-in flows complete. */
  advance(ms: number): void;
}

type Body = Record<string, unknown>;
interface Answer {
  status: number;
  body?: unknown;
  text?: string;
  zip?: string;
}
type Route = [
  method: string,
  pattern: RegExp,
  handle: (m: RegExpMatchArray, body: Body, query: URLSearchParams) => Answer,
];

const TERMINAL_STATES = new Set(["in_review", "done", "failed", "cancelled", "closed_unmerged"]);
const ok = (body: unknown = { status: "ok" }): Answer => ({ status: 200, body });
const notFound: Answer = { status: 404, body: { detail: "Not found" } };

/** A stand-in for the browser's EventSource: enough of it for the run and turn streams. */
class FakeEventSource {
  readyState = 1;
  onerror: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  private listeners = new Map<string, Set<(ev: MessageEvent) => void>>();

  constructor(readonly url: string, private readonly onClose: (es: FakeEventSource) => void) {}

  addEventListener(type: string, fn: (ev: MessageEvent) => void) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(fn);
  }

  removeEventListener(type: string, fn: (ev: MessageEvent) => void) {
    this.listeners.get(type)?.delete(fn);
  }

  emit(type: string, data: string, lastEventId = "") {
    if (this.readyState === 2) return;
    const ev = new MessageEvent(type, { data, lastEventId });
    this.listeners.get(type)?.forEach((fn) => fn(ev));
    if (type === "message") this.onmessage?.(ev);
  }

  fail() {
    if (this.readyState === 2) return;
    this.onerror?.(new Event("error"));
  }

  close() {
    this.readyState = 2;
    this.onClose(this);
  }
}

const floorStreamOf = (url: string) => url.match(/^\/api\/floor\/runs\/([^/?]+)\/stream$/)?.[1];

/**
 * One events.jsonl line of the fake's runs as the contract's `run_event` frame, the way
 * `api/floor_stream.py` `line_view` reads it: `seq` is its line number, `text` the line's text
 * when it has some, else `$ <command>`.
 */
function runEventFrame(line: string, n: number): string {
  const e = JSON.parse(line) as { type?: string; at?: string; text?: string; command?: string };
  const text = e.text?.trim() ? e.text.trim() : e.command?.trim() ? `$ ${e.command.trim()}` : "";
  return JSON.stringify({ seq: n, at: e.at ?? "", kind: e.type ?? "line", text, guardrail: null });
}

export function createFakeBackend(
  scenario: ScenarioName,
  { now = Date.now() }: { now?: number } = {}
): FakeBackend {
  const world = seedWorld(scenario, now);
  world.conversation = seedConversation(scenario, world);
  world.earlier = seedEarlier(scenario, world);
  const requests: string[] = [];
  const streams = new Set<FakeEventSource>();
  const terminals: FakeTerminalSocket[] = [];
  const iso = (offsetMs = 0) => new Date(world.now + offsetMs).toISOString();
  const nextId = (prefix: string) => `${prefix}_${(world.seq += 1)}`;
  const findRun = (runId: string) => world.runs.find((r) => r.run_id === decodeURIComponent(runId));
  const relay = fakeRelay(world, findRun);
  const dropAttention = (pred: (item: AttentionItem) => boolean) => {
    world.attention = world.attention.filter((item) => !pred(item));
  };

  /**
   * Run a write that decides `approvalId`; when it succeeds, keep the view the owner decided as
   * the decided list shows it (#220): its status, `decided_at`, the receipt and no actions.
   */
  function deciding(approvalId: string, status: ApprovalView["status"], receipt: string, write: () => Answer): Answer {
    const shown = approvalLookup(world, approvalId);
    const reply = write();
    if (shown && shown.status === "pending" && reply.status < 300) {
      world.decisions.push({ ...shown, status, decided_at: iso(), actions: [], requires_hold: false, receipt });
    }
    return reply;
  }

  function runEvent(run: FakeRun, event: { type: string; text?: string; command?: string }) {
    const line = JSON.stringify({ ...event, at: iso() });
    run.events.push(line);
    run.last_event_at = iso();
    const n = run.events.length;
    for (const es of streams) {
      if (es.url === `/api/runs/${run.run_id}/stream`) es.emit("run_event", line);
      if (es.url === `/api/floor/runs/${run.run_id}/stream`) es.emit("run_event", runEventFrame(line, n), `f:${n}`);
    }
  }

  /** A chat frame to the run's contract streams (#312); the legacy stream has none. */
  const sendChat: ChatSend = (run, event, data, id) => {
    for (const es of streams) if (es.url === `/api/floor/runs/${run.run_id}/stream`) es.emit(event, data, id);
  };

  function endStreams(run: FakeRun) {
    const end = JSON.stringify({ run_id: run.run_id, state: run.state });
    for (const es of [...streams]) {
      if (es.url === `/api/runs/${run.run_id}/stream`) es.emit("end", end);
      if (es.url === `/api/floor/runs/${run.run_id}/stream`) es.emit("run_end", end);
    }
  }

  /**
   * The next bay number, as live (`floorplan` numbers every run of the install in launch order,
   * #269): one past the highest, so an install's first run is bay 1, not its issue number.
   */
  const nextBay = () => Math.max(0, ...world.runs.map((r) => r.seq ?? r.issue_number)) + 1;

  function queueRun(factoryId: string, issueNumber: number, title: string, attempt = 1, parent: FakeRun | null = null): FakeRun {
    const elapsed = world.now - world.start;
    const run: FakeRun = {
      run_id: nextId("run"),
      seq: nextBay(),
      parent_run_id: parent?.run_id ?? null,
      factory_id: factoryId,
      issue_number: issueNumber,
      attempt,
      target: "sandbox",
      state: "queued",
      title,
      summary: null,
      last_event_at: iso(),
      pr_url: null,
      events: [],
      script: world.firstSession
        ? firstSessionScript(elapsed, world.factories.find((f) => f.factory_id === factoryId)?.config.repo ?? "acme/connector")
        : [
            { at: elapsed + 2000, state: "dispatched", event: { type: "dispatched", text: "Sandbox starting" } },
            { at: elapsed + 5000, state: "running", event: { type: "run_started", text: "Agent started" } },
          ],
    };
    world.runs.unshift(run);
    return run;
  }

  const validationChanged = (id: string) => {
    for (const es of streams) if (es.url === `/api/validations/${id}/stream`) es.emit("changed", JSON.stringify({ validation_id: id }));
  };

  const routes: Route[] = [
    // The Floorplan views (#198)
    ["GET", /^\/api\/floor$/, (_m, _b, q) => ok(runsView(world, q))],
    ["GET", /^\/api\/floor\/stats$/, (_m, _b, q) => ok(floorStatsView(world, q))],
    [
      "GET",
      /^\/api\/floor\/runs\/([^/]+)$/,
      (m) => {
        const run = findRun(m[1]);
        return run ? ok(runView(world, run)) : notFound;
      },
    ],
    ["GET", /^\/api\/approvals$/, () => ok(approvalsView(world))],
    [
      "GET",
      /^\/api\/approvals\/([^/]+)$/,
      (m) => {
        const found = approvalLookup(world, decodeURIComponent(m[1]));
        return found ? ok(found) : { status: 404, body: { detail: "Approval not found" } };
      },
    ],
    ["GET", /^\/api\/connections$/, () => ok(connectionsView(world))],
    ["GET", /^\/api\/agent$/, () => ok(agentView(world))],
    ["GET", /^\/api\/conversation$/, (_m, _b, q) => ok(conversationPage(world, q.get("before")))],

    // The legacy routes the workstation reads and every write uses
    ["GET", /^\/api\/me$/, () => ok({ csrf_token: world.csrf, ...world.me })],
    ["GET", /^\/api\/auth\/status$/, () => ok({ auth_state: world.authState })],
    [
      "GET",
      /^\/api\/github\/auth\/status$/,
      () => ok({ configured: world.github.configured, authenticated: world.github.login !== null, login: world.github.login }),
    ],
    ["GET", /^\/api\/attention$/, () => ok({ items: world.attention, worker_paused: world.worker.paused })],
    ["GET", /^\/api\/factories$/, () => ok({ factories: world.factories })],
    ["GET", /^\/api\/runs$/, () => ok({ runs: world.runs.map(({ events, script, ...run }) => run) })],
    ["GET", /^\/api\/worker\/status$/, () => ok(world.worker)],
    ["GET", /^\/api\/preferences$/, () => ok({ preferences: world.preferences })],
    ["GET", /^\/api\/setup\/status$/, () => ok(world.setup)],
    ["GET", /^\/api\/omnigent\/status$/, () => ok(world.omnigent)],
    ["GET", /^\/api\/a2ui\/conversations$/, () => ok({ conversations: world.conversations })],
    ["GET", /^\/api\/a2ui\/conversations\/([^/]+)$/, (m) => world.details[decodeURIComponent(m[1])] ? ok(world.details[decodeURIComponent(m[1])]) : notFound],
    ["GET", /^\/api\/terminal\/sessions$/, () => ok({ sessions: [], max_sessions: 2 })],
    ["GET", /^\/api\/terminal\/ug\/status$/, () => ok({ phase: "disabled", enabled: false, installed: false, configured: false })],
    [
      "GET",
      /^\/api\/auth\/secure-code$/,
      () => ok({ state: world.secureCode.state, renews_until: world.secureCode.renewsUntil, scopes: [] }),
    ],
    [
      "GET",
      /^\/api\/runs\/([^/]+)\/stream$/,
      (m) => {
        const run = findRun(m[1]);
        if (!run) return notFound;
        const blocks = run.events.map((e) => `event: run_event\ndata: ${e}\n\n`).join("");
        return { status: 200, text: `${blocks}event: end\ndata: ${JSON.stringify({ run_id: run.run_id, state: run.state })}\n\n` };
      },
    ],

    ["POST", /^\/api\/worker\/(pause|resume)$/, (m) => ((world.worker.paused = m[1] === "pause"), ok({ paused: world.worker.paused }))],
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/cancel$/,
      (m) => {
        const run = findRun(m[1]);
        if (!run) return notFound;
        run.state = "cancelled";
        run.script = [];
        endStreams(run);
        return ok({ run_id: run.run_id, state: run.state });
      },
    ],
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/retry$/,
      (m) => {
        const run = findRun(m[1]);
        if (!run) return notFound;
        dropAttention((i) => i.run_id === run.run_id);
        const next = queueRun(run.factory_id, run.issue_number, run.title ?? "", run.attempt + 1, run);
        return ok({ run_id: next.run_id, attempt: next.attempt });
      },
    ],
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/input$/,
      (m) => {
        const run = findRun(m[1]);
        if (!run || run.state !== "awaiting_input") return { status: 404, body: { detail: "Run not awaiting input" } };
        if (world.answered.includes(run.run_id)) return { status: 409, body: { detail: "Run input has already been answered" } };
        return deciding(`question:${run.run_id}`, "answered", "Answered", () => {
          // As live: the run stays awaiting_input until the worker's next pass; its question is answered
          world.answered.push(run.run_id);
          runEvent(run, { type: "owner_answer", text: "Answer received" });
          return ok({ run_id: run.run_id, recorded: true });
        });
      },
    ],
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/approvals\/(\d+)\/(approve|reject)$/,
      (m) => {
        const item = world.attention.find((i) => i.run_id === decodeURIComponent(m[1]));
        const call = item?.approvals?.find((c) => c.request_id === Number(m[2]));
        if (!item || !call) return notFound;
        if (call.status !== "pending") return { status: 409, body: { detail: "Already decided." } };
        const approve = m[3] === "approve";
        return deciding(`command:${call.request_id}`, approve ? "approved" : "denied", approve ? "Allowed" : "Denied", () => {
          call.status = approve ? "approved" : "rejected";
          return ok();
        });
      },
    ],
    [
      "POST",
      /^\/api\/tickets\/([^/]+)\/(\d+)\/approve$/,
      (m) => {
        const id = `ticket:${decodeURIComponent(m[1])}:${m[2]}`;
        const item = world.attention.find((i) => i.id === id);
        if (!item) return { status: 409, body: { detail: "Already decided." } };
        dropAttention((i) => i.id === id);
        const run = queueRun(decodeURIComponent(m[1]), Number(m[2]), item.title ?? "");
        return ok({ run_id: run.run_id, run_state: run.state });
      },
    ],
    [
      "POST",
      /^\/api\/proposals\/(\d+)\/approve$/,
      (m) => {
        const item = world.attention.find((i) => i.kind === "proposed_run" && i.intake_id === Number(m[1]));
        if (!item) return { status: 409, body: { detail: "Already decided." } };
        return deciding(`proposal:${m[1]}`, "approved", "Approved", () => {
          dropAttention((i) => i === item);
          const tickets = (item.tickets ?? []).map((t) => ({
            issue_number: t.issue_number,
            run_id: queueRun(item.factory_id ?? "", t.issue_number, t.title).run_id,
          }));
          linkProposalRuns(world, `proposal:${m[1]}`, tickets.map((t) => t.run_id));
          return ok({ tickets });
        });
      },
    ],
    [
      "POST",
      /^\/api\/proposals\/(\d+)\/dismiss$/,
      (m) => deciding(`proposal:${m[1]}`, "denied", "Denied", () => (dropAttention((i) => i.intake_id === Number(m[1])), ok())),
    ],
    [
      "POST",
      /^\/api\/mcp-approvals\/([^/]+)\/(approve|reject)$/,
      (m) =>
        deciding(
          `tool_write:${decodeURIComponent(m[1])}`,
          m[2] === "approve" ? "approved" : "denied",
          m[2] === "approve" ? "Allowed" : "Denied",
          () => (dropAttention((i) => i.approval_id === decodeURIComponent(m[1])), ok())
        ),
    ],
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/flags\/dismiss$/,
      (m, body) => {
        // As `attention.dismiss_judge_flags` (#220): bound to the results event the card showed
        const runId = decodeURIComponent(m[1]);
        const dismissed = world.decisions.some((d) => d.approval_id === `flag:${runId}` && d.flag?.results_event_id === body.results_event_id);
        if (dismissed) return { status: 409, body: { detail: "Already dismissed" } };
        const item = world.attention.find((i) => i.kind === "injection" && i.run_id === runId);
        if (!item) return { status: 404, body: { detail: "No flagged content to dismiss" } };
        if (body.results_event_id !== world.flagEvents[runId]) {
          return { status: 409, body: { detail: "The flags changed since you reviewed them: refresh and look again" } };
        }
        return deciding(`flag:${runId}`, "dismissed", "Dismissed", () => {
          dropAttention((i) => i === item);
          return ok({ run_id: runId, status: "dismissed" });
        });
      },
    ],
    [
      "POST",
      /^\/api\/github\/auth\/start$/,
      () => {
        // As `GitHubTokenVault.start_device_flow` once it holds a token (#220)
        if (world.github.login) return { status: 409, body: { detail: "GitHub is already connected." } };
        world.github.flowId = nextId("gh_flow");
        world.github.expiresAt = world.now + FAKE_CODE_TTL.github;
        return ok({
          flow_id: world.github.flowId,
          user_code: FAKE_CODES.github,
          verification_uri: "https://github.com/login/device",
          expires_in: FAKE_CODE_TTL.github / 1000,
          interval: 2,
        });
      },
    ],
    [
      "POST",
      /^\/api\/github\/auth\/poll$/,
      (_m, body) => {
        // The vault's own answers (backend/codaf/github/vault.py)
        if (body.flow_id !== world.github.flowId) return { status: 400, body: { detail: "Unknown or expired GitHub device flow_id" } };
        if (world.now >= (world.github.expiresAt ?? Infinity)) {
          world.github.flowId = null;
          return { status: 400, body: { detail: "GitHub device flow error: expired_token" } };
        }
        world.github.pollsUntilAuth -= 1;
        if (world.github.pollsUntilAuth > 0) return ok({ status: "pending" });
        world.github.login = "partner-dev";
        world.github.flowId = null;
        return ok({ status: "authenticated", login: world.github.login });
      },
    ],
    ["POST", /^\/api\/github\/auth\/logout$/, () => ((world.github.login = null), ok())],
    [
      "POST",
      /^\/api\/auth\/secure-code\/start$/,
      () => {
        world.secureCode = { ...world.secureCode, flowId: nextId("sc_flow"), expiresAt: world.now + FAKE_CODE_TTL.databricks, triesLeft: 3 };
        return ok({
          state: "code_shown",
          flow_id: world.secureCode.flowId,
          user_code: FAKE_CODES.databricks,
          verification_uri: `https://${world.me.app_host}/oidc/v1/device`,
          expires_in: FAKE_CODE_TTL.databricks / 1000,
          tries_left: 3,
        });
      },
    ],
    [
      "POST",
      /^\/api\/auth\/secure-code\/confirm$/,
      (_m, body) => {
        // The secure-code service's own codes and copy (backend/codaf/auth/secure_code.py)
        const fail = (code: string, message: string, extra: Record<string, unknown> = {}): Answer => ({
          status: 400,
          body: { error: { code, message, tries_left: null, restart: false, ...extra } },
        });
        const sc = world.secureCode;
        if (!sc.flowId || body.flow_id !== sc.flowId) {
          return fail("unknown_flow", "This sign-in is no longer active. Start again.", { restart: true });
        }
        if (world.now >= (sc.expiresAt ?? Infinity)) {
          world.secureCode = { ...sc, flowId: null, expiresAt: null };
          return fail("flow_expired", "The sign-in code expired. Start again.", { restart: true });
        }
        if (String(body.confirmation_code ?? "").trim() !== FAKE_CODES.confirmation) {
          const left = (sc.triesLeft ?? 3) - 1;
          if (left <= 0) {
            world.secureCode = { ...sc, flowId: null, expiresAt: null, triesLeft: 0 };
            return fail("too_many_tries", "That confirmation code didn't match 3 times. Start again.", { tries_left: 0, restart: true });
          }
          world.secureCode = { ...sc, triesLeft: left };
          return fail("invalid_confirmation_code", "That confirmation code didn't match. Check it and try again.", { tries_left: left });
        }
        world.secureCode = { state: "signed_in", renewsUntil: Math.floor(world.now / 1000) + 24 * 3600, flowId: null };
        return ok({ state: "signed_in", renews_until: world.secureCode.renewsUntil, scopes: ["all-apis", "offline_access"] });
      },
    ],
    [
      "POST",
      /^\/api\/auth\/secure-code\/sign-out$/,
      () => ((world.secureCode = { state: "signed_out", renewsUntil: null, flowId: null }), ok({ state: "signed_out", renews_until: null })),
    ],
    // The owner's one conversation (#210): the reply streams in steps on `advance`
    ["POST", /^\/api\/a2ui\/turn$/, (_m, body) => ({ status: 202, body: { status: "accepted", ...startTurn(world, String(body.prompt ?? "")) } })],
    ["POST", /^\/api\/a2ui\/event$/, () => ok()],
    // New conversation and Earlier conversations (#303)
    ...earlierRoutes(world),
    // The Agent sheet's skills and preferences writes (S5)
    ...agentRoutes(world),
    // Archive, restore and delete (#266)
    ...archiveRoutes(world, () => iso()),
    // The Sandbox setting and reusable Sandboxes (#290)
    ...sandboxRoutes(world),
    // Close a worker chat and message the worker (#312)
    ...chatRoutes(world, sendChat),
    // Partner validations (#379)
    ...validationRoutes(world.validations, validationChanged, nextId),
    // Take control's ticket (#350)
    ...relay.routes,
  ];

  function answer(method: string, path: string, query: URLSearchParams, headers: Headers, body: Body): Answer {
    const key = `${method} ${path}`;
    const failure = world.failures[key];
    if (failure) return failure;
    if (method !== "GET" && headers.get("X-CoDAF-CSRF") !== world.csrf) {
      return { status: 403, body: { detail: "Missing or invalid X-CoDAF-CSRF token" } };
    }
    for (const [m, pattern, handle] of routes) {
      const match = m === method ? path.match(pattern) : null;
      if (match) return handle(match, body, query);
    }
    return notFound;
  }

  const transport: Transport = {
    async fetch(input, init) {
      const method = (init?.method ?? "GET").toUpperCase();
      const [path, qs = ""] = input.split("?", 2);
      requests.push(`${method} ${path}`);
      let body: Body = {};
      try {
        body = typeof init?.body === "string" && init.body ? (JSON.parse(init.body) as Body) : {};
      } catch {
        return new Response(JSON.stringify({ detail: "Invalid JSON" }), { status: 422 });
      }
      const reply = answer(method, path, new URLSearchParams(qs), new Headers(init?.headers), body);
      if (reply.status === 204) return new Response(null, { status: 204 });
      if (reply.text !== undefined) {
        return new Response(reply.text, { status: reply.status, headers: { "Content-Type": "text/event-stream" } });
      }
      if (reply.zip !== undefined) return new Response(reply.zip, { status: reply.status, headers: { "Content-Type": "application/zip" } });
      return new Response(JSON.stringify(reply.body ?? null), {
        status: reply.status,
        headers: { "Content-Type": "application/json" },
      });
    },
    openStream(url) {
      const es = new FakeEventSource(url, (closed) => streams.delete(closed));
      streams.add(es);
      requests.push(`STREAM ${url.split("?")[0]}`);
      queueMicrotask(() => {
        if (world.dropStreams) return es.fail();
        // A turn stream replays the turn as it stands; `advance` sends the rest
        const turnId = url.match(/^\/api\/a2ui\/stream\/([^/?]+)$/)?.[1];
        if (turnId) {
          const turn = agentTurn(world, decodeURIComponent(turnId));
          return turn ? es.emit("turn", JSON.stringify(turn)) : es.fail();
        }
        const validationId = url.match(/^\/api\/validations\/([^/]+)\/stream$/)?.[1];
        if (validationId) return es.emit("changed", JSON.stringify({ validation_id: validationId }));
        // The contract run stream (#220): frames with their SSE ids; a missing run ends at once
        const floorRunId = floorStreamOf(url);
        if (floorRunId) {
          const run = findRun(floorRunId);
          if (!run) return es.emit("run_end", JSON.stringify({ run_id: decodeURIComponent(floorRunId), state: null }));
          run.events.forEach((line, i) => es.emit("run_event", runEventFrame(line, i + 1), `f:${i + 1}`));
          for (const f of chatBacklog(world, run)) es.emit(f.event, f.data, f.id);
          // An open chat keeps the stream open past the run's end: run_end only after chat_closed
          if (TERMINAL_STATES.has(run.state) && !chatLive(world, run)) es.emit("run_end", JSON.stringify({ run_id: run.run_id, state: run.state }));
          return;
        }
        const runId = url.match(/^\/api\/runs\/([^/]+)\/stream$/)?.[1];
        const run = runId ? findRun(runId) : undefined;
        if (!run) return es.fail();
        for (const line of run.events) es.emit("run_event", line);
        if (TERMINAL_STATES.has(run.state)) es.emit("end", JSON.stringify({ run_id: run.run_id, state: run.state }));
      });
      return es as unknown as EventSource;
    },
    openSocket(path) {
      requests.push(`SOCKET ${path}`);
      const socket = relay.open(path);
      if (socket) terminals.push(socket as FakeTerminalSocket);
      return socket;
    },
  };

  return {
    scenario,
    transport,
    world,
    requests,
    terminals,
    advance(ms: number) {
      world.now += ms;
      const elapsed = world.now - world.start;
      if (world.worker.heartbeat_age_seconds !== null) world.worker.heartbeat_age_seconds = 4;
      // As the live worker's `resume_answered_runs`: the answered run is done, attempt+1 queues
      for (const runId of world.answered.splice(0)) {
        dropAttention((i) => i.kind === "awaiting_input" && i.run_id === runId);
        const run = findRun(runId);
        if (!run) continue;
        run.state = "done";
        run.script = [];
        endStreams(run);
        queueRun(run.factory_id, run.issue_number, run.title ?? "", run.attempt + 1, run);
      }
      stepChats(world, sendChat);
      for (const turn of stepConversation(world)) {
        for (const es of streams) if (es.url === `/api/a2ui/stream/${turn.turn_id}`) es.emit("turn", JSON.stringify(turn));
      }
      for (const run of world.runs) {
        if (holdForOwner(world, run, elapsed)) continue;
        while (run.script.length > 0 && run.script[0].at <= elapsed) {
          const step = run.script.shift()!;
          // As the live worker: paused, no GitHub to publish to (#258), or no sign-in to last the
          // run (Gate #6, #272), nothing queued starts
          if ((world.worker.paused || !world.github.login || signInHolds(world)) && run.state === "queued") {
            run.script.unshift(step);
            break;
          }
          if (step.state) run.state = step.state;
          if (step.omni_session !== undefined) run.omni_session = step.omni_session;
          if (step.pr_url) run.pr_url = step.pr_url;
          if (step.results) run.results = step.results;
          if (step.event) runEvent(run, step.event);
          if (TERMINAL_STATES.has(run.state)) endStreams(run);
          if (step.ask) {
            askOwner(world, run, elapsed);
            break;
          }
        }
      }
      stepValidations(world.validations, validationChanged);
      relay.step();
    },
  };
}
