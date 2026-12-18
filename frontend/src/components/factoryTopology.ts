/**
 * Pure data model + pixel layout for the Factory Topology strip.
 *
 * One source of truth feeds both renderers: the crisp SVG fallback and the lazy-loaded
 * Three.js scene (`factoryScene.ts`). Nothing here touches the DOM, WebGL, or `three`, so it
 * stays in the main bundle and is fully unit-testable in jsdom.
 */

import { readinessLabel, type UgPhase } from "../terminal/readiness";

export type FabricTone = "ok" | "warn" | "err" | "idle";
export type FabricKind = "hub" | "service" | "run" | "slot";
export type FabricRow = "hub" | "upstream" | "runs";

export interface TopologyRun {
  run_id: string;
  target: string;
  state: string;
}

export interface TopologyInput {
  workerPaused: boolean;
  /**
   * Heartbeat liveness from `/api/worker/status`: `false` once the heartbeat is stale, `null` or
   * absent while it is unknown (no heartbeat yet), which keeps the live map.
   */
  workerOnline?: boolean | null;
  authState: string;
  githubLogin: string | null;
  runs: readonly TopologyRun[];
  /**
   * Browser Terminal readiness (#126) driving the Unity Gateway node: `null` while it is unknown.
   * Omitted (undefined) keeps the session-only reading for callers without a terminal.
   */
  terminalPhase?: UgPhase | null;
  /** Most run nodes the strip can show before folding the rest into a "+N more" node. */
  maxRuns?: number;
}

export interface FabricNode {
  id: string;
  kind: FabricKind;
  row: FabricRow;
  label: string;
  detail: string;
  tone: FabricTone;
  /** The link to the Control Plane is established (solid) rather than pending (dashed). */
  linked: boolean;
  /** This link carries work whenever the worker is live (it keeps its packets while paused). */
  active: boolean;
  /** Work is moving along this link right now: `active` and the worker not paused or offline. */
  flowing: boolean;
}

export interface FactoryTopology {
  hub: FabricNode;
  upstream: FabricNode[];
  runs: FabricNode[];
  paused: boolean;
  /** The worker's heartbeat is stale while it is not paused: nothing can be moving. */
  offline: boolean;
  /** One-line plain-text reading of the whole map (collapsed bar + assistive tech). */
  summary: string;
}

/**
 * Runs in these states are finished and leave the map. A `failed` run has stopped for good (a
 * retry is a new run), so it is settled, not "in flight"; `needs_human` stays as a blocked node.
 */
const SETTLED_STATES: ReadonlySet<string> = new Set([
  "done",
  "closed_unmerged",
  "cancelled",
  "failed",
]);
/** Runs in these states are being worked on by the worker right now. */
const EXECUTING_STATES: ReadonlySet<string> = new Set([
  "queued",
  "dispatched",
  "running",
  "publishing",
]);
const BLOCKED_STATES: ReadonlySet<string> = new Set(["needs_human"]);
const WAITING_STATES: ReadonlySet<string> = new Set(["awaiting_input", "paused_auth"]);

export const DEFAULT_MAX_RUNS = 4;

function runTone(state: string): FabricTone {
  if (BLOCKED_STATES.has(state)) return "err";
  if (WAITING_STATES.has(state)) return "warn";
  if (EXECUTING_STATES.has(state) || state === "in_review") return "ok";
  return "idle";
}

function databricksService(id: string, label: string, authState: string, halted: boolean): FabricNode {
  const running = authState === "RUNNING";
  const obo = authState === "INTERACTIVE_OBO_ONLY";
  const connected = running || obo;
  const loading = authState === "LOADING";
  return {
    id,
    kind: "service",
    row: "upstream",
    label,
    detail: running
      ? "Connected"
      : obo
        ? "Connected (SSO OBO)"
        : loading
          ? "Checking session"
          : "Needs Databricks sign-in",
    tone: connected ? "ok" : loading ? "idle" : "warn",
    linked: connected,
    active: connected,
    flowing: connected && !halted,
  };
}

const GATEWAY_TONES: Record<UgPhase, FabricTone> = {
  ready: "ok",
  provisioning: "idle",
  awaiting_bearer: "idle",
  awaiting_session: "warn",
  paused_auth: "warn",
  idle: "warn",
  error: "err",
  disabled: "idle",
};

/** The Unity Gateway node says exactly what the terminal bar's pill says. */
function gatewayService(phase: UgPhase | null, halted: boolean): FabricNode {
  const linked = phase === "ready";
  return {
    id: "gateway",
    kind: "service",
    row: "upstream",
    label: "Unity Gateway",
    detail: phase === null ? "Checking terminal" : readinessLabel(phase).replace(/…$/, ""),
    tone: phase === null ? "idle" : GATEWAY_TONES[phase],
    linked,
    active: linked,
    flowing: linked && !halted,
  };
}

function joinNames(names: string[]): string {
  if (names.length <= 1) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

export function buildTopology(input: TopologyInput): FactoryTopology {
  const paused = input.workerPaused;
  // An owner pause is the deliberate state, so it outranks a stale heartbeat
  const offline = !paused && input.workerOnline === false;
  const halted = paused || offline;
  const maxRuns = Math.max(1, input.maxRuns ?? DEFAULT_MAX_RUNS);

  const hub: FabricNode = {
    id: "hub",
    kind: "hub",
    row: "hub",
    label: "Control Plane",
    detail: paused ? "Worker paused" : offline ? "Worker offline" : "Worker active",
    tone: halted ? "warn" : "ok",
    linked: true,
    active: true,
    flowing: !halted,
  };

  const upstream: FabricNode[] = [
    databricksService("genie", "Genie One", input.authState, halted),
    input.terminalPhase === undefined
      ? databricksService("gateway", "Unity Gateway", input.authState, halted)
      : gatewayService(input.terminalPhase, halted),
    {
      id: "github",
      kind: "service",
      row: "upstream",
      label: "GitHub",
      detail: input.githubLogin ?? "Sign in required",
      tone: input.githubLogin ? "ok" : "warn",
      linked: Boolean(input.githubLogin),
      active: Boolean(input.githubLogin),
      flowing: Boolean(input.githubLogin) && !halted,
    },
  ];

  const inFlight = input.runs.filter((r) => !SETTLED_STATES.has(r.state));
  const runs: FabricNode[] = [];
  if (inFlight.length === 0) {
    runs.push({
      id: "runs-idle",
      kind: "slot",
      row: "runs",
      label: "No runs in flight",
      detail: "Sandboxes idle",
      tone: "idle",
      linked: false,
      active: false,
      flowing: false,
    });
  } else {
    const overflow = inFlight.length > maxRuns;
    const shown = overflow ? inFlight.slice(0, maxRuns - 1) : inFlight;
    for (const r of shown) {
      const executing = EXECUTING_STATES.has(r.state);
      runs.push({
        id: `run:${r.run_id}`,
        kind: "run",
        row: "runs",
        label: r.run_id,
        detail: `${r.target} · ${r.state.replace(/_/g, " ")}`,
        tone: runTone(r.state),
        linked: true,
        active: executing,
        flowing: executing && !halted,
      });
    }
    if (overflow) {
      const rest = inFlight.length - shown.length;
      runs.push({
        id: "runs-more",
        kind: "slot",
        row: "runs",
        label: `+${rest} more`,
        detail: "runs in flight",
        tone: "idle",
        linked: true,
        active: false,
        flowing: false,
      });
    }
  }

  const connected = upstream.filter((n) => n.linked).map((n) => n.label);
  const servicePart =
    connected.length === upstream.length
      ? `${joinNames(connected)} connected`
      : `${connected.length} of ${upstream.length} services connected`;
  const runPart =
    inFlight.length === 0
      ? "no runs in flight"
      : `${inFlight.length} ${inFlight.length === 1 ? "run" : "runs"} in flight`;

  return {
    hub,
    upstream,
    runs,
    paused,
    offline,
    summary: `${hub.detail} · ${runPart} · ${servicePart}`,
  };
}

/* ------------------------------------------------------------------ */
/* Pixel layout                                                        */
/* ------------------------------------------------------------------ */

export const FABRIC_HEIGHT = 128;
export const FABRIC_DEFAULT_WIDTH = 960;
/** Below this strip width the map folds into its one-line summary bar. */
export const FABRIC_MIN_WIDTH = 560;
/**
 * A folded strip only unfolds once it is this much wider than the fold point. The map is taller
 * than its summary bar, so without the margin a page whose scrollbar appears only for the taller
 * strip would fold, lose the scrollbar, unfold, and repeat forever.
 */
export const FABRIC_UNFOLD_MARGIN = 24;

/** Matches the section cards' 22px content inset so the strip lines up with the view below. */
const LABEL_INSET = 22;
const HUB_X = LABEL_INSET + 20;
const BRANCH_START = 158;
/** Keeps the far-right label clear of the collapse control. */
const RIGHT_RESERVE = 48;
const RUN_ROW_SHIFT = 36;
const MIN_RUN_SLOT = 150;

export interface PlacedNode extends FabricNode {
  /** Node centre, in CSS px from the strip's top-left corner. */
  x: number;
  y: number;
  /** -1 far … 0 hub plane … +1 near. The scene scales this into world depth. */
  depth: number;
  labelX: number;
  labelY: number;
  labelWidth: number;
  /** Labels sit to the right of branch nodes and underneath the hub. */
  labelSide: "right" | "below";
}

export interface PlacedTopology {
  width: number;
  height: number;
  /** Y of the horizontal trunk every branch leaves from. */
  trunkY: number;
  hub: PlacedNode;
  upstream: PlacedNode[];
  runs: PlacedNode[];
  paused: boolean;
  offline: boolean;
}

/** How many run nodes fit across a strip of this width without labels colliding. */
export function runCapacity(width: number): number {
  const usable = width - RIGHT_RESERVE - (BRANCH_START + RUN_ROW_SHIFT);
  return Math.max(1, Math.min(DEFAULT_MAX_RUNS, Math.floor(usable / MIN_RUN_SLOT)));
}

function placeRow(
  nodes: FabricNode[],
  startX: number,
  endX: number,
  y: number,
  depth: number,
  minSlots: number
): PlacedNode[] {
  const slots = Math.max(nodes.length, minSlots);
  const slot = (endX - startX) / slots;
  return nodes.map((node, i) => {
    const x = Math.round(startX + slot * i + 6);
    return {
      ...node,
      x,
      y,
      depth,
      labelX: x + 15,
      labelY: y,
      labelWidth: Math.max(48, Math.floor(slot - 30)),
      labelSide: "right" as const,
    };
  });
}

export function layoutTopology(
  topology: FactoryTopology,
  width: number = FABRIC_DEFAULT_WIDTH,
  height: number = FABRIC_HEIGHT
): PlacedTopology {
  const w = Math.max(FABRIC_MIN_WIDTH, Math.round(width));
  const h = Math.round(height);
  const trunkY = Math.round(h * 0.485);
  const topY = Math.round(h * 0.235);
  const bottomY = Math.round(h * 0.75);
  const endX = w - RIGHT_RESERVE;

  const hub: PlacedNode = {
    ...topology.hub,
    x: HUB_X,
    y: trunkY,
    depth: 0,
    labelX: LABEL_INSET,
    labelY: bottomY,
    labelWidth: BRANCH_START - LABEL_INSET - 24,
    labelSide: "below",
  };

  return {
    width: w,
    height: h,
    trunkY,
    hub,
    upstream: placeRow(topology.upstream, BRANCH_START, endX, topY, -1, 3),
    runs: placeRow(topology.runs, BRANCH_START + RUN_ROW_SHIFT, endX, bottomY, 1, 3),
    paused: topology.paused,
    offline: topology.offline,
  };
}

export interface BranchPoint {
  x: number;
  y: number;
  /** 0 at the trunk … 1 at the node; the scene eases depth along this. */
  t: number;
}

const BRANCH_RADIUS = 10;
const NODE_GAP = 11;

/**
 * Polyline (CSS px) for one branch: leaves the trunk through a rounded corner, then runs
 * vertically into the node. Shared by the SVG fallback path and the 3D fat-line + packet path.
 */
export function branchPoints(node: PlacedNode, trunkY: number, cornerSteps = 8): BranchPoint[] {
  const dir = node.y < trunkY ? -1 : 1;
  const r = Math.min(BRANCH_RADIUS, Math.abs(node.y - trunkY) / 2);
  const endY = node.y - dir * NODE_GAP;
  const span = r * (Math.PI / 2) + Math.abs(endY - (trunkY + dir * r));
  const points: BranchPoint[] = [];
  for (let i = 0; i <= cornerSteps; i += 1) {
    const a = (i / cornerSteps) * (Math.PI / 2);
    points.push({
      x: node.x - r + r * Math.sin(a),
      y: trunkY + dir * r * (1 - Math.cos(a)),
      t: (r * a) / span,
    });
  }
  points.push({ x: node.x, y: endY, t: 1 });
  return points;
}

/** X where the trunk hands over to a node's branch corner. */
export function branchJunctionX(node: PlacedNode, trunkY: number): number {
  return node.x - Math.min(BRANCH_RADIUS, Math.abs(node.y - trunkY) / 2);
}
