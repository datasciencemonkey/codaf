import type { ReusableSandboxView, SandboxSettingsView } from "../sandboxes";
import type { RunView } from "../views";
import { chatLive, chatOf } from "./chat.fake";
import type { FakeRun, World } from "./scenarios.fake";

/**
 * The Sandbox setting and the owner's reusable Sandboxes (#290), as `backend/codaf/api/
 * sandboxes.py` answers them:
 * - only Sandboxes PartyFact recorded as created are listed (anything else is a 404);
 * - Stop and Delete answer 409 while a run is working in one, or while it is being created; an
 *   open chat (#313) refuses neither: both close it, as #315 does (the UI warns on Delete);
 * - `active_runs` counts the runs working in it and the open chats, out of `capacity` (4, #315);
 * - a new one is `creating` for a few seconds of the fake's clock, then `ready`;
 * - Delete is the only thing that removes one, and the setting falls back if it was in use.
 */

export interface FakeBox {
  name: string;
  status: ReusableSandboxView["status"] | "deleted";
  status_reason: string | null;
  /** What the Sandboxes API says (`ReusableSandboxView.state`). */
  state: NonNullable<ReusableSandboxView["state"]>;
  created_at: number;
}

export interface FakeSandboxes {
  mode: SandboxSettingsView["mode"];
  selected: string | null;
  boxes: FakeBox[];
}

/** How many active runs a box takes at once (`reusable.SHARED_SANDBOX_CAPACITY`, #315). */
const CAPACITY = 4;

/** The backend's cap (`reusable.MAX_REUSABLE_SANDBOXES`). */
const MAX_BOXES = 3;
/** How long a new one is `creating` on the fake's clock. */
const CREATE_MS = 3_000;
const BUSY = new Set(["dispatched", "running", "publishing"]);
const SIGN_IN = "Sign in with secure code first: PartyFact makes and changes Sandboxes as you";
const NOT_FOUND = "No reusable Sandbox of yours has that name";
const CREATING = "It is still being created and hardened. Wait a minute";
const AT_CAP = `You have ${MAX_BOXES} reusable Sandboxes. Delete one to create another`;

export const noSandboxes = (): FakeSandboxes => ({ mode: "new_each_run", selected: null, boxes: [] });

const sandboxesOf = (world: World): FakeSandboxes => (world.sandboxes ??= noSandboxes());
const signedIn = (world: World) => world.secureCode.state === "signed_in";
const iso = (ms: number) => new Date(ms).toISOString();

/** A box's status now: a new one is ready once the worker had time to harden it. */
function statusOf(world: World, box: FakeBox): FakeBox["status"] {
  if (box.status === "creating" && world.now - box.created_at >= CREATE_MS) {
    box.status = "ready";
    box.state = "running";
  }
  return box.status;
}

const inUseBy = (world: World, name: string) =>
  world.runs.find((r) => r.box === name && BUSY.has(r.state))?.run_id ?? null;
/** A box's active runs (#315): the ones working in it, and the open chats of ones that shipped. */
const activeIn = (world: World, name: string) =>
  world.runs.filter((r) => r.box === name && (BUSY.has(r.state) || chatLive(world, r))).length;

/** Stop and Delete close the open chats in a box first, with the reason on each run (#315). */
function closeChatsIn(world: World, name: string, reason: string) {
  for (const r of world.runs) {
    const chat = chatOf(world, r);
    if (r.box === name && chat && chatLive(world, r)) Object.assign(chat, { state: "closed", busy: null, closed_reason: reason });
  }
}

/** `AgentView.sandboxes` and every Sandbox write's reply. */
export function sandboxSettings(world: World): SandboxSettingsView {
  const s = sandboxesOf(world);
  const live = s.boxes.filter((b) => statusOf(world, b) !== "deleted");
  const creating = live.some((b) => b.status === "creating");
  const blocked = !signedIn(world) ? SIGN_IN : !creating && live.length >= MAX_BOXES ? AT_CAP : null;
  return {
    mode: s.mode,
    sandbox_name: s.mode === "reuse" ? s.selected : null,
    sandboxes: live.map((b) => {
      const user = inUseBy(world, b.name);
      const free = user === null && b.status !== "creating";
      const active = activeIn(world, b.name);
      return {
        name: b.name,
        status: b.status as ReusableSandboxView["status"],
        status_reason: b.status_reason,
        // Signed out, the backend asks the Sandboxes API nothing
        state: signedIn(world) ? b.state : null,
        created_at: iso(b.created_at),
        in_use_by_run_id: user,
        selected: s.mode === "reuse" && s.selected === b.name,
        can_select: b.status === "ready" || b.status === "creating",
        // An open chat refuses neither: both close it (the Delete says so first, #318)
        can_stop: free && signedIn(world) && (b.state === "running" || b.state === "starting"),
        can_delete: free,
        active_runs: active,
        capacity: CAPACITY,
      } satisfies ReusableSandboxView;
    }),
    can_create: blocked === null,
    create_blocked_reason: blocked,
  } satisfies SandboxSettingsView;
}

/**
 * The run's Sandbox link when it ran in a reusable one: kept after the run (`ended`, no
 * `deleted_at`) until the owner deletes the Sandbox. Null for a run in a new Sandbox.
 */
export function reusableLink(world: World, run: FakeRun, terminal: boolean): RunView["sandbox"] | undefined {
  if (!run.box) return undefined;
  const box = world.sandboxes?.boxes.find((b) => b.name === run.box);
  const deleted = !box || box.status === "deleted";
  return {
    name: run.box,
    state: deleted ? "deleted" : terminal ? "ended" : run.state === "dispatched" ? "starting" : "running",
    url: null,
    deleted_at: deleted ? iso(world.now - 60_000) : null,
    reusable: true,
  };
}

type Body = Record<string, unknown>;
type Answer = { status: number; body?: unknown };
type Route = [method: string, pattern: RegExp, handle: (m: RegExpMatchArray, body: Body) => Answer];

const refuse = (status: number, detail: string): Answer => ({ status, body: { detail } });

export function sandboxRoutes(world: World): Route[] {
  const reply = (): Answer => ({ status: 200, body: sandboxSettings(world) });
  const mine = (name: string) => sandboxesOf(world).boxes.find((b) => b.name === decodeURIComponent(name));
  const free = (box: FakeBox | undefined): Answer | null => {
    if (!box) return refuse(404, NOT_FOUND);
    if (statusOf(world, box) === "creating") return refuse(409, CREATING);
    const user = inUseBy(world, box.name);
    return user ? refuse(409, `Run ${user} is using it. Wait for the run to end, or cancel it`) : null;
  };
  const fallBack = (name: string) => {
    const s = sandboxesOf(world);
    if (s.selected === name) Object.assign(s, { mode: "new_each_run", selected: null });
  };
  return [
    [
      "PUT",
      /^\/api\/sandboxes\/setting$/,
      (_m, body) => {
        const s = sandboxesOf(world);
        if (body.mode === "new_each_run") {
          Object.assign(s, { mode: "new_each_run", selected: null });
          return reply();
        }
        const box = mine(String(body.sandbox_name ?? ""));
        if (!box || box.status === "deleted") return refuse(404, NOT_FOUND);
        if (statusOf(world, box) === "failed" || box.status === "retired") {
          return refuse(409, box.status_reason ?? "PartyFact no longer runs in it. Create another");
        }
        Object.assign(s, { mode: "reuse", selected: box.name });
        return reply();
      },
    ],
    [
      "POST",
      /^\/api\/sandboxes$/,
      () => {
        const view = sandboxSettings(world);
        if (!view.can_create) return refuse(409, view.create_blocked_reason ?? AT_CAP);
        const s = sandboxesOf(world);
        if (!s.boxes.some((b) => b.status === "creating")) {
          const hex = (world.seq++).toString(16).padStart(10, "0").slice(-10);
          s.boxes.push({ name: `pf-box-${hex}`, status: "creating", status_reason: null, state: "starting", created_at: world.now });
        }
        return reply();
      },
    ],
    [
      "POST",
      /^\/api\/sandboxes\/([^/]+)\/stop$/,
      (m) => {
        const box = mine(m[1]);
        if (box?.status === "deleted") return refuse(404, NOT_FOUND);
        const refused = free(box);
        if (refused) return refused;
        if (!signedIn(world)) return refuse(409, SIGN_IN);
        closeChatsIn(world, box!.name, "The shared Sandbox was stopped.");
        box!.state = "stopped";
        return reply();
      },
    ],
    [
      "DELETE",
      /^\/api\/sandboxes\/([^/]+)$/,
      (m) => {
        const box = mine(m[1]);
        const refused = free(box);
        if (refused) return refused;
        if (box!.status !== "deleted") {
          if (!signedIn(world)) return refuse(409, SIGN_IN);
          box!.status = "deleted";
          fallBack(box!.name);
          closeChatsIn(world, box!.name, "The shared Sandbox was deleted.")
        }
        return reply();
      },
    ],
  ];
}
