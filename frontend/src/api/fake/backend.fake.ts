import type { Transport } from "../http";
import type { A2UIEnvelope, AttentionItem } from "../types";
import { FAKE_CODE_TTL, FAKE_CODES, seedWorld, type FakeRun, type ScenarioName, type World } from "./scenarios.fake";
import { agentView, approvalsView, connectionsView, conversationView, runsView, runView } from "./views.fake";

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
  /** Move the clock: run scripts step, streams emit, sign-in flows complete. */
  advance(ms: number): void;
}

type Body = Record<string, unknown>;
interface Answer {
  status: number;
  body?: unknown;
  text?: string;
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

  emit(type: string, data: string) {
    if (this.readyState === 2) return;
    const ev = new MessageEvent(type, { data });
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

export function createFakeBackend(
  scenario: ScenarioName,
  { now = Date.now() }: { now?: number } = {}
): FakeBackend {
  const world = seedWorld(scenario, now);
  const requests: string[] = [];
  const streams = new Set<FakeEventSource>();
  const iso = (offsetMs = 0) => new Date(world.now + offsetMs).toISOString();
  const nextId = (prefix: string) => `${prefix}_${(world.seq += 1)}`;
  const findRun = (runId: string) => world.runs.find((r) => r.run_id === decodeURIComponent(runId));
  const dropAttention = (pred: (item: AttentionItem) => boolean) => {
    world.attention = world.attention.filter((item) => !pred(item));
  };

  function runEvent(run: FakeRun, event: { type: string; text?: string; command?: string }) {
    const line = JSON.stringify({ ...event, at: iso() });
    run.events.push(line);
    run.last_event_at = iso();
    for (const es of streams) if (es.url === `/api/runs/${run.run_id}/stream`) es.emit("run_event", line);
  }

  function endStreams(run: FakeRun) {
    for (const es of [...streams]) {
      if (es.url === `/api/runs/${run.run_id}/stream`) {
        es.emit("end", JSON.stringify({ run_id: run.run_id, state: run.state }));
      }
    }
  }

  function queueRun(factoryId: string, issueNumber: number, title: string, attempt = 1): FakeRun {
    const elapsed = world.now - world.start;
    const run: FakeRun = {
      run_id: nextId("run"),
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
      script: [
        { at: elapsed + 2000, state: "dispatched", event: { type: "dispatched", text: "Sandbox starting" } },
        { at: elapsed + 5000, state: "running", event: { type: "run_started", text: "Agent started" } },
      ],
    };
    world.runs.unshift(run);
    return run;
  }

  // A turn's reply streams a short card, then ends (a write: it does not wait for `advance`)
  function replyToTurn(es: FakeEventSource, surfaceId: string, conversationId: string, prompt: string) {
    const card = (seq: number, text: string): A2UIEnvelope => ({
      envelope_seq: seq,
      surface_id: surfaceId,
      conversation_id: conversationId,
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId,
          components: [
            { id: "root", component: "Card", props: { title: "Agent" }, children: [{ id: "t", component: "Text", props: { text } }] },
          ],
        },
      },
    });
    const final = card(2, `I'd start one run in a Sandbox for this: ${prompt}`);
    queueMicrotask(() => {
      es.emit("a2ui", JSON.stringify(card(1, "Thinking…")));
      es.emit("a2ui", JSON.stringify(final));
      const detail = world.details[conversationId];
      detail.turns = [...(detail.turns ?? []), { surface_id: surfaceId, mode: "plan_coding", prompt, envelope: final }];
      es.emit("end", "{}");
    });
  }

  const routes: Route[] = [
    // The Floorplan views (#198)
    ["GET", /^\/api\/floor$/, (_m, _b, q) => ok(runsView(world, q))],
    [
      "GET",
      /^\/api\/floor\/runs\/([^/]+)$/,
      (m) => {
        const run = findRun(m[1]);
        return run ? ok(runView(world, run)) : notFound;
      },
    ],
    ["GET", /^\/api\/approvals$/, () => ok(approvalsView(world))],
    ["GET", /^\/api\/connections$/, () => ok(connectionsView(world))],
    ["GET", /^\/api\/agent$/, () => ok(agentView(world))],
    ["GET", /^\/api\/conversation$/, () => ok(conversationView(world))],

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
    ["GET", /^\/api\/skills$/, () => ok(world.skills)],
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
        const next = queueRun(run.factory_id, run.issue_number, run.title ?? "", run.attempt + 1);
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
        // As live: the run stays awaiting_input, still listed, until the worker's next pass
        world.answered.push(run.run_id);
        runEvent(run, { type: "owner_answer", text: "Answer received" });
        return ok({ run_id: run.run_id, recorded: true });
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
        call.status = m[3] === "approve" ? "approved" : "rejected";
        return ok();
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
        dropAttention((i) => i === item);
        const tickets = (item.tickets ?? []).map((t) => ({
          issue_number: t.issue_number,
          run_id: queueRun(item.factory_id ?? "", t.issue_number, t.title).run_id,
        }));
        return ok({ tickets });
      },
    ],
    ["POST", /^\/api\/proposals\/(\d+)\/dismiss$/, (m) => (dropAttention((i) => i.intake_id === Number(m[1])), ok())],
    ["POST", /^\/api\/mcp-approvals\/([^/]+)\/(approve|reject)$/, (m) => (dropAttention((i) => i.approval_id === decodeURIComponent(m[1])), ok())],
    [
      "POST",
      /^\/api\/github\/auth\/start$/,
      () => {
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
    [
      "POST",
      /^\/api\/a2ui\/turn$/,
      (_m, body) => {
        let conversationId = typeof body.conversation_id === "string" ? body.conversation_id : null;
        if (!conversationId || !world.details[conversationId]) {
          conversationId = nextId("conv");
          world.details[conversationId] = { conversation_id: conversationId, mode: String(body.mode ?? "plan_coding"), turns: [] };
          world.conversations.unshift({ conversation_id: conversationId, factory_id: null, mode: String(body.mode ?? "plan_coding"), title: String(body.prompt ?? "").slice(0, 60), updated_at: iso() });
        }
        const surfaceId = nextId("surf");
        return { status: 202, body: { status: "accepted", conversation_id: conversationId, surface_id: surfaceId, stream_url: `/api/a2ui/turns/${surfaceId}/stream?c=${conversationId}&p=${encodeURIComponent(String(body.prompt ?? ""))}` } };
      },
    ],
    ["POST", /^\/api\/a2ui\/event$/, () => ok()],
    ["PUT", /^\/api\/skills\/settings$/, (_m, body) => ((world.skills = { ...world.skills, settings: { catalog: String(body.catalog), schema: "partyfact_you" } }), ok())],
    ["POST", /^\/api\/skills\/publish-vendored$/, () => ((world.skills = { ...world.skills, vendored: { status: "published", detail: "57 skills", running: false, progress: null } }), ok())],
  ];

  function answer(method: string, path: string, query: URLSearchParams, headers: Headers, body: Body): Answer {
    const key = `${method} ${path}`;
    const failure = world.failures[key];
    if (failure) return failure;
    if (method !== "GET" && headers.get("X-CoDAF-CSRF") !== world.csrf) {
      return { status: 403, body: { detail: "CSRF token missing or invalid" } };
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
      if (reply.text !== undefined) {
        return new Response(reply.text, { status: reply.status, headers: { "Content-Type": "text/event-stream" } });
      }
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
        const turn = url.match(/^\/api\/a2ui\/turns\/([^/]+)\/stream\?c=([^&]+)&p=(.*)$/);
        if (turn) return replyToTurn(es, turn[1], turn[2], decodeURIComponent(turn[3]));
        const runId = url.match(/^\/api\/runs\/([^/]+)\/stream$/)?.[1];
        const run = runId ? findRun(runId) : undefined;
        if (!run) return es.fail();
        for (const line of run.events) es.emit("run_event", line);
        if (TERMINAL_STATES.has(run.state)) es.emit("end", JSON.stringify({ run_id: run.run_id, state: run.state }));
      });
      return es as unknown as EventSource;
    },
  };

  return {
    scenario,
    transport,
    world,
    requests,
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
        queueRun(run.factory_id, run.issue_number, run.title ?? "", run.attempt + 1);
      }
      for (const run of world.runs) {
        while (run.script.length > 0 && run.script[0].at <= elapsed) {
          const step = run.script.shift()!;
          if (world.worker.paused && run.state === "queued") {
            run.script.unshift(step);
            break;
          }
          if (step.state) run.state = step.state;
          if (step.pr_url) run.pr_url = step.pr_url;
          if (step.results) run.results = step.results;
          if (step.event) runEvent(run, step.event);
          if (TERMINAL_STATES.has(run.state)) endStreams(run);
        }
      }
    },
  };
}
