/**
 * The Cell in three.js (Floorplan spec §4.3, #227): one run's Sandbox seen end-on, as a barrel.
 * Evolved from Home's `eventScene.ts` (which stays as it is): the same caller-made context, the
 * same render-on-demand loop, the same exact critically damped camera spring, the same
 * sRGB-mixed palette. What changes is the unit: one run, not an event of many.
 *
 * Every number comes from `cellGeometry.ts`, the values the S1 SVG `CellGlyph` draws, in its
 * units: one world unit is one view-box unit, x right, y up (the SVG's y negated), z towards the
 * viewer. Every front rim lies in the z = 0 plane, so seen straight on through a long lens the
 * scene is the SVG's picture; the depth is what WebGL adds. The guardrail rings are a barrel
 * running back from the front plane. The run's line rises out of the barrel, from deep inside
 * the Sandbox to the front plane at the outer band, where results land.
 *
 * Motion, every piece of it driven by real state, played once, then still:
 * - The focus dolly: from the plan view (a long lens, no tilt: the SVG's picture) the camera
 *   moves in once, widening its lens so the front plane keeps its size while the barrel opens up
 *   in depth, and settles at a small tilt. Then it follows the mouse a few degrees.
 * - `pulse()`, once per real run event (the caller coalesces them to one per 500 ms): the Sandbox
 *   flashes, a glint travels the line out to the run's head, and the head sends one ring out.
 * - A new stage grows the line to its new ring. Marks that arrive (a guardrail, a block) are
 *   simply there, as the bay's own row says it in words and motion.
 * At rest nothing is drawn. Hidden or off-screen nothing plays; on return the final state is.
 */
import {
  BufferGeometry,
  Color,
  DoubleSide,
  Float32BufferAttribute,
  Mesh,
  MeshBasicMaterial,
  PerspectiveCamera,
  Scene,
  WebGLRenderer,
  type Object3D,
} from "three";
import { Line2 } from "three/addons/lines/Line2.js";
import { LineGeometry } from "three/addons/lines/LineGeometry.js";
import { LineMaterial } from "three/addons/lines/LineMaterial.js";
import { LineSegments2 } from "three/addons/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/addons/lines/LineSegmentsGeometry.js";
import { polar, type Point } from "../home/eventDisplay/geometry";
import { BAND, BLOCK_SPAN, CORE, RINGS, TICK, VIEW, layoutCell, lineLength, linePoint, reachRadius } from "./cellGeometry";
import type { CellModel } from "./runToCellModel";

/** Solid sRGB hex colours, read from the Floor's tokens. */
export interface CellPalette {
  /** The bay's ground (--canvas): fades mix towards it. */
  ground: string;
  /** Guardrail rings and an unstarted core (--rule-strong). */
  ring: string;
  /** The outer band (--rule over the ground). */
  band: string;
  /** A started core's rim (--ink-secondary). */
  started: string;
  /** The registration ticks (--ink-muted). */
  tick: string;
  /** The glint's tint (--ink). */
  ink: string;
  claude: string;
  codex: string;
  /** Guardrail marks and a stopped run's block (--stop). */
  stop: string;
  /** A landed result (--hit). */
  hit: string;
}

export interface CellSceneOptions {
  canvas: HTMLCanvasElement;
  /** Created by the caller, so a missing WebGL2 context never reaches three's error path. */
  context: WebGL2RenderingContext;
  palette: CellPalette;
  model: CellModel;
  /** The box in CSS px, [width, height]. */
  size: [number, number];
  /** Dolly in from the plan view (a live run just focused); false: the rest pose, one frame. */
  dolly: boolean;
  onFirstFrame?: () => void;
  /** A pulse started (true) or finished playing (false). */
  onPulse?: (playing: boolean) => void;
}

export interface CellSceneHandle {
  setModel(model: CellModel): void;
  setPalette(palette: CellPalette): void;
  setSize(width: number, height: number): void;
  setVisible(visible: boolean): void;
  /** Pointer over the box, each axis in [-1, 1]; (0, 0) is the rest tilt. */
  setPointer(x: number, y: number): void;
  /** One real run event: a glint runs out along the line. Ignored while hidden. */
  pulse(): void;
  dispose(): void;
}

const HALF = VIEW / 2;
/** The plan view: a lens this long draws the barrel flat, within a third of a pixel of the SVG. */
const PLAN_FOV = 1.5;
/** At rest the lens is wider, so the barrel reads in depth (the front plane keeps its size). */
const REST_FOV = 26;
const REST_PITCH = 10;
const REST_YAW = -6;
const POINTER_TILT = 5;
/** Critically damped: ω = 8 settles within 2 % in about 0.7 s. */
const OMEGA = 8;
/**
 * The barrel is a funnel: every ring's wall runs back from the front plane to a floor that is
 * deepest at the core (the Sandbox, a well) and level with the front plane at the band. The run's
 * line lies on that floor, so it climbs out of the Sandbox through each ring's back rim.
 */
const DEPTH = 22;
/** How far behind the front plane the funnel's floor lies at radius r. */
const floorAt = (r: number) => -DEPTH * Math.max(0, 1 - r / BAND.inner);
/** Line samples from the core to the band: the drawn line ends within half a pixel of its head. */
const STEPS = 128;
const CIRCLE_STEPS = 160;
const MAX_PIXEL_RATIO = 2;
/** A block's thickness behind the front plane. */
const SLAB = 2.5;
/** The glint's length along the line, in view units (about 14 px in the 200 px box). */
const GLINT = 7;
/** The head's ring grows to this radius as it fades. */
const PING_RADIUS = 6.5;
/** One clock (Floorplan spec §4.1): --dur-2 280 ms, --dur-3 420 ms. */
const DUR = { 2: 280, 3: 420 } as const;

const rad = (deg: number) => (deg * Math.PI) / 180;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const world = ([x, y]: Point, z = 0): [number, number, number] => [x, -y, z];

/** Mixed in sRGB, the space the tokens are authored in, so a mix equals CSS opacity over ground. */
function mix(base: string, top: string, alpha: number): Color {
  const a = new Color().setStyle(base, "srgb-linear");
  const b = new Color().setStyle(top, "srgb-linear");
  a.lerp(b, alpha);
  return new Color().setRGB(a.r, a.g, a.b, "srgb");
}

/**
 * CSS `cubic-bezier(x1, y1, x2, y2)`: the eased value for a time fraction, by Newton's method,
 * falling back to bisection. The Floor's one curve is `--ease-out`.
 */
function cubicBezier(x1: number, y1: number, x2: number, y2: number): (x: number) => number {
  const cx = 3 * x1;
  const bx = 3 * (x2 - x1) - cx;
  const ax = 1 - cx - bx;
  const cy = 3 * y1;
  const by = 3 * (y2 - y1) - cy;
  const ay = 1 - cy - by;
  const sx = (t: number) => ((ax * t + bx) * t + cx) * t;
  const sy = (t: number) => ((ay * t + by) * t + cy) * t;
  return (x) => {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    let t = x;
    for (let i = 0; i < 8; i++) {
      const err = sx(t) - x;
      const slope = (3 * ax * t + 2 * bx) * t + cx;
      if (Math.abs(err) < 1e-6) return sy(t);
      if (Math.abs(slope) < 1e-6) break;
      t -= err / slope;
    }
    let lo = 0;
    let hi = 1;
    t = x;
    for (let i = 0; i < 40 && Math.abs(sx(t) - x) > 1e-6; i++) {
      if (sx(t) < x) lo = t;
      else hi = t;
      t = (lo + hi) / 2;
    }
    return sy(t);
  };
}
const EASE_OUT = cubicBezier(0.16, 1, 0.3, 1);
const LINEAR = (x: number) => x;

/** A value eased from where it is to a target over a fixed time; settled values cost nothing. */
class Tween {
  value: number;
  private from: number;
  private to: number;
  private start = 0;
  private duration = 1;
  private ease: (x: number) => number = LINEAR;
  active = false;

  constructor(value: number) {
    this.value = value;
    this.from = value;
    this.to = value;
  }

  /** Where it is going (its value once settled). */
  get target(): number {
    return this.to;
  }

  /** Ease to `to`; with `animate` false (hidden, or before the first frame), jump there. */
  play(to: number, duration: number, ease: (x: number) => number, now: number, animate: boolean, from = this.value): void {
    if (!animate) {
      this.value = to;
      this.to = to;
      this.active = false;
      return;
    }
    Object.assign(this, { from, to, start: now, duration, ease, active: true, value: from });
  }

  step(now: number): void {
    if (!this.active) return;
    const x = (now - this.start) / this.duration;
    if (x >= 1) this.finish();
    else this.value = this.from + (this.to - this.from) * this.ease(Math.max(0, x));
  }

  finish(): void {
    this.value = this.to;
    this.active = false;
  }
}

interface Spring {
  value: number;
  velocity: number;
}

/** One exact step of a critically damped spring: x(t) = target + (c1 + c2·t)·e^(−ωt). */
function stepSpring(s: Spring, target: number, dt: number, settle: number): void {
  const c1 = s.value - target;
  const c2 = s.velocity + OMEGA * c1;
  const decay = Math.exp(-OMEGA * dt);
  s.value = target + (c1 + c2 * dt) * decay;
  s.velocity = (c2 - OMEGA * (c1 + c2 * dt)) * decay;
  if (Math.abs(s.value - target) < settle && Math.abs(s.velocity) < settle * 25) {
    s.value = target;
    s.velocity = 0;
  }
}

function circle(radius: number, z: number, out: number[], steps = CIRCLE_STEPS): void {
  for (let i = 0; i < steps; i++) {
    out.push(...world(polar(radius, (360 * i) / steps), z), ...world(polar(radius, (360 * (i + 1)) / steps), z));
  }
}

/** An arc of radius r, `span` degrees either side of `angle`, as line segments at depth z. */
function arc(radius: number, angle: number, span: number, z: number, out: number[]): void {
  const steps = Math.max(4, Math.ceil(span / 1.5));
  for (let i = 0; i < steps; i++) {
    const a = angle - span + (2 * span * i) / steps;
    const b = angle - span + (2 * span * (i + 1)) / steps;
    out.push(...world(polar(radius, a), z), ...world(polar(radius, b), z));
  }
}

const segments = (positions: number[]) => new LineSegmentsGeometry().setPositions(positions);

/** A triangle soup as a non-indexed geometry. */
function soup(positions: number[]): BufferGeometry {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute(positions, 3));
  return geometry;
}

function quad(out: number[], a: number[], b: number[], c: number[], d: number[]): void {
  out.push(...a, ...b, ...c, ...a, ...c, ...d);
}

/** The cylinder walls of rings 1–5 and the core, from the front rim back to the barrel's depth. */
function wallGeometry(): BufferGeometry {
  const out: number[] = [];
  for (const radius of [CORE, ...RINGS]) {
    for (let i = 0; i < CIRCLE_STEPS; i++) {
      const a = polar(radius, (360 * i) / CIRCLE_STEPS);
      const b = polar(radius, (360 * (i + 1)) / CIRCLE_STEPS);
      quad(out, world(a, 0), world(b, 0), world(b, floorAt(radius)), world(a, floorAt(radius)));
    }
  }
  return soup(out);
}

/** A filled disc in the front plane. */
function discGeometry(radius: number): BufferGeometry {
  const out: number[] = [];
  for (let i = 0; i < 64; i++) {
    out.push(0, 0, 0, ...world(polar(radius, (360 * i) / 64)), ...world(polar(radius, (360 * (i + 1)) / 64)));
  }
  return soup(out);
}

/** A block on the band, `span` degrees either side of `angle`: its front face and its sides. */
function blockGeometry(angle: number): { front: BufferGeometry; sides: BufferGeometry } {
  const front: number[] = [];
  const sides: number[] = [];
  const { inner, outer } = BAND;
  const steps = 8;
  for (let i = 0; i < steps; i++) {
    const a = angle - BLOCK_SPAN + (2 * BLOCK_SPAN * i) / steps;
    const b = angle - BLOCK_SPAN + (2 * BLOCK_SPAN * (i + 1)) / steps;
    quad(front, world(polar(inner, a)), world(polar(outer, a)), world(polar(outer, b)), world(polar(inner, b)));
    for (const r of [inner, outer]) quad(sides, world(polar(r, a)), world(polar(r, b)), world(polar(r, b), -SLAB), world(polar(r, a), -SLAB));
  }
  for (const a of [angle - BLOCK_SPAN, angle + BLOCK_SPAN]) {
    quad(sides, world(polar(inner, a)), world(polar(outer, a)), world(polar(outer, a), -SLAB), world(polar(inner, a), -SLAB));
  }
  return { front: soup(front), sides: soup(sides) };
}

/** The camera at rest, or springing there; `dolly` 0 is the plan view and 1 the rest lens. */
interface CameraState {
  dolly: Spring;
  pitch: Spring;
  yaw: Spring;
}

/** The marks a run is built from: a change rebuilds them (the reach and the pulse do not). */
function runKey(m: CellModel): string {
  const { guards, block } = layoutCell(m);
  return [m.agent, m.heading, m.rho, block?.part, block?.angle.toFixed(3), ...guards.map((g) => g.part)].join("|");
}

/** The parts of a model that change the picture (the words do not). */
const pictureKey = (m: CellModel) =>
  [m.agent, m.heading, m.rho, m.progress, m.started, m.waiting, m.guards.hook, m.guards.judgeBlocked, m.guards.judgeFlagged, m.block, m.finished].join("|");

export function createCellScene(options: CellSceneOptions): CellSceneHandle {
  const { canvas, context, onFirstFrame, onPulse } = options;
  const renderer = new WebGLRenderer({ canvas, context, antialias: true, alpha: true });
  renderer.setClearColor(0x000000, 0);
  const scene = new Scene();
  const camera = new PerspectiveCamera(REST_FOV, 1, 1, 1000);

  let palette = options.palette;
  let model = options.model;
  let width = 0;
  let height = 0;
  let visible = true;
  let dirty = true;
  let disposed = false;
  let painted = false;
  let frameId = 0;
  let lastTime = 0;
  let pulsing = false;
  const pointer = { x: 0, y: 0 };
  const cam: CameraState = {
    dolly: { value: options.dolly ? 0 : 1, velocity: 0 },
    pitch: { value: options.dolly ? 0 : REST_PITCH, velocity: 0 },
    yaw: { value: options.dolly ? 0 : REST_YAW, velocity: 0 },
  };
  const now = () => performance.now();
  const animating = () => visible && painted;

  // ---- The barrel: built once, recoloured on a theme change
  const flat = { side: DoubleSide, depthTest: false, depthWrite: false } as const;
  const wallMaterial = new MeshBasicMaterial(flat);
  const coreMaterial = new MeshBasicMaterial(flat);
  const rimFront = new LineMaterial({ linewidth: 1, depthTest: false });
  const rimBack = new LineMaterial({ linewidth: 1, depthTest: false });
  const bandLines = new LineMaterial({ linewidth: 1, depthTest: false });
  const ticks = new LineMaterial({ linewidth: 1, depthTest: false });
  const coreRim = new LineMaterial({ linewidth: 1, depthTest: false });
  const coreRimDashed = new LineMaterial({ linewidth: 1, depthTest: false, dashed: true, dashSize: 1, gapSize: 1 });

  const front: number[] = [];
  const back: number[] = [];
  for (const r of RINGS) {
    circle(r, 0, front);
    circle(r, floorAt(r), back);
  }
  circle(CORE, floorAt(CORE), back);
  const band: number[] = [];
  circle(BAND.inner, 0, band);
  circle(BAND.outer, 0, band);
  const tick: number[] = [];
  for (const a of [0, 90, 180, 270]) tick.push(...world(polar(TICK.from, a)), ...world(polar(TICK.to, a)));
  const corePositions: number[] = [];
  circle(CORE, 0, corePositions, 96);

  const walls = new Mesh(wallGeometry(), wallMaterial);
  const core = new Mesh(discGeometry(CORE), coreMaterial);
  const coreLine = new LineSegments2(segments(corePositions), coreRim);
  coreLine.computeLineDistances();
  const statics: [Object3D, number][] = [
    [walls, 0],
    [new LineSegments2(segments(back), rimBack), 1],
    [new LineSegments2(segments(front), rimFront), 2],
    [new LineSegments2(segments(band), bandLines), 2],
    [new LineSegments2(segments(tick), ticks), 2],
    [core, 20],
    [coreLine, 21],
  ];
  for (const [object, order] of statics) {
    object.renderOrder = order;
    object.frustumCulled = false;
    scene.add(object);
  }

  // ---- The run: its line, the glint and the head, rebuilt only for a different run
  const lineSolid = new LineMaterial({ linewidth: 1.5, depthTest: false });
  // The S1 dash (3 px on, 2.5 off) in view units at the 200 px box
  const lineDashed = new LineMaterial({ linewidth: 1.5, depthTest: false, dashed: true, dashSize: 1.5, gapSize: 1.25 });
  const glintMaterial = new LineMaterial({ linewidth: 2.5, depthTest: false, dashed: true, dashSize: GLINT, gapSize: 1e5 });
  const packetMaterial = new MeshBasicMaterial(flat);
  const headMaterial = new MeshBasicMaterial(flat);
  // The one transparent part, so it is drawn after everything else: the ring the head sends out
  const pingMaterial = new LineMaterial({ linewidth: 1.5, depthTest: false, transparent: true });
  const guardBar = new LineMaterial({ linewidth: 3, depthTest: false });
  const guardOutline = new LineMaterial({ linewidth: 1, depthTest: false });
  const blockFront = new MeshBasicMaterial(flat);
  const blockSides = new MeshBasicMaterial(flat);

  const pingPositions: number[] = [];
  circle(1, 0, pingPositions, 48);
  const ping = new LineSegments2(segments(pingPositions), pingMaterial);
  const head = new Mesh(discGeometry(1), headMaterial);
  const packet = new Mesh(discGeometry(1), packetMaterial);
  packet.visible = false;
  for (const [object, order] of [[packet, 12], [head, 40], [ping, 41]] as const) {
    object.renderOrder = order;
    object.frustumCulled = false;
    scene.add(object);
  }

  interface RunParts {
    key: string;
    /** Cumulative world length at each sample, for the glint. */
    lengths: number[];
    /** The full path's arc length in the plane (to the band). */
    planLength: number;
    line: Line2;
    glint: Line2;
    guards: LineSegments2[];
    block: { front: Mesh; sides: Mesh } | null;
  }
  let run: RunParts | null = null;

  /** The line's point `s` along it, in world space. */
  const pointOnLine = (s: number) => {
    const p = linePoint(model.heading, model.rho, s);
    return world(p, floorAt(Math.hypot(p[0], p[1])));
  };

  function buildRun(): RunParts {
    const { rho } = model;
    const planLength = lineLength(rho, BAND.inner);
    const positions: number[] = [];
    const lengths: number[] = [0];
    let previous: number[] | null = null;
    for (let i = 0; i <= STEPS; i++) {
      const p = pointOnLine((planLength * i) / STEPS);
      positions.push(...p);
      if (previous) lengths.push(lengths[i - 1] + Math.hypot(p[0] - previous[0], p[1] - previous[1], p[2] - previous[2]));
      previous = p;
    }
    const geometry = new LineGeometry().setPositions(positions);
    const line = new Line2(geometry, model.waiting ? lineDashed : lineSolid);
    line.computeLineDistances();
    // The glint draws the same geometry with one long dash, slid along by its offset
    const glint = new Line2(geometry, glintMaterial);
    line.renderOrder = 10;
    glint.renderOrder = 11;
    glint.visible = false;

    // A guardrail mark lies on its ring's floor, where the line crosses it
    const layout = layoutCell(model);
    const guards = layout.guards.map((g) => {
      const out: number[] = [];
      arc(g.radius, g.angle, g.span, floorAt(RINGS[g.ring - 1]), out);
      const object = new LineSegments2(segments(out), g.weight > 1 ? guardBar : guardOutline);
      object.renderOrder = 30;
      return object;
    });
    let block: RunParts["block"] = null;
    if (layout.block) {
      const shape = blockGeometry(layout.block.angle);
      block = { sides: new Mesh(shape.sides, blockSides), front: new Mesh(shape.front, blockFront) };
      block.sides.renderOrder = 50;
      block.front.renderOrder = 51;
    }
    const parts: RunParts = { key: runKey(model), lengths, planLength, line, glint, guards, block };
    for (const object of partsOf(parts)) {
      object.frustumCulled = false;
      scene.add(object);
    }
    return parts;
  }

  const partsOf = (parts: RunParts): (Line2 | LineSegments2 | Mesh)[] => [
    parts.line,
    parts.glint,
    ...parts.guards,
    ...(parts.block ? [parts.block.sides, parts.block.front] : []),
  ];

  function destroyRun(): void {
    if (!run) return;
    for (const object of partsOf(run)) scene.remove(object);
    // The line and the glint share one geometry
    run.line.geometry.dispose();
    for (const g of run.guards) g.geometry.dispose();
    run.block?.front.geometry.dispose();
    run.block?.sides.geometry.dispose();
    run = null;
  }

  // ---- What moves: the line's reach and the pulse (the Sandbox's flash, the glint, the ping)
  const progress = new Tween(model.progress);
  const glint = new Tween(1);
  const pingT = new Tween(1);
  const flash = new Tween(0);
  const tweens = [progress, glint, pingT, flash];


  function applyModel(): void {
    if (!run || run.key !== runKey(model)) {
      destroyRun();
      run = buildRun();
    }
    run.line.material = model.waiting ? lineDashed : lineSolid;
    coreLine.material = model.started ? coreRim : coreRimDashed;
    // A new stage grows (or, for a retry, shortens) the line: interruptible, from where it is
    if (model.progress !== progress.target) progress.play(model.progress, DUR[3], EASE_OUT, now(), animating());
    applyColours();
    applyReach();
  }

  /** The drawn line ends at the animated reach, and the head sits exactly there. */
  function applyReach(): void {
    if (!run) return;
    const reach = reachRadius(progress.value);
    const s = lineLength(model.rho, reach);
    const shown = reach > 0;
    run.line.visible = shown;
    head.visible = shown;
    const count = Math.ceil((s / run.planLength) * STEPS);
    run.line.geometry.instanceCount = Math.max(1, Math.min(STEPS, count));
    const p = pointOnLine(s);
    head.position.set(...p);
    ping.position.set(...p);
    // The head is a 2 px disc whatever the box size
    head.scale.setScalar((2 * VIEW) / Math.max(1, Math.min(width, height)));
    // The glint: a packet running from the core's edge to the head, with a short trail. The trail
    // is one dash of the line's own geometry, placed by world length along the line
    const worldLength = (target: number) => {
      const i = clamp(Math.floor((target / run!.planLength) * STEPS), 0, STEPS - 1);
      const t = (target / run!.planLength) * STEPS - i;
      return run!.lengths[i] + (run!.lengths[i + 1] - run!.lengths[i]) * clamp(t, 0, 1);
    };
    const start = lineLength(model.rho, CORE);
    const travelling = glint.active && s > start;
    const sAt = start + (s - start) * glint.value;
    const at = worldLength(sAt);
    glintMaterial.dashSize = Math.max(0.01, Math.min(GLINT, at - worldLength(start)));
    glintMaterial.dashOffset = glintMaterial.dashSize - at;
    run.glint.visible = travelling;
    packet.visible = travelling;
    packet.position.set(...pointOnLine(sAt));
    packet.scale.setScalar((2.5 * VIEW) / Math.max(1, Math.min(width, height)));
    ping.visible = pingT.active && shown;
    ping.scale.setScalar(1 + (PING_RADIUS - 1) * pingT.value);
  }

  /** Relative luminance of the ground below one half: the dark theme. */
  const darkGround = () => {
    const c = new Color().setStyle(palette.ground);
    return 0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b < 0.5;
  };

  /** The colours that move with a pulse, set every frame it plays. */
  function applyPulseColours(): void {
    // The Sandbox flashes in the agent's colour as an event leaves it
    const agent = model.agent === "claude" ? palette.claude : palette.codex;
    coreRim.color.copy(mix(palette.started, agent, flash.value));
    coreMaterial.color.copy(mix(palette.ground, agent, 0.16 * flash.value));
    pingMaterial.opacity = 1 - pingT.value;
  }

  function applyColours(): void {
    const agent = model.agent === "claude" ? palette.claude : palette.codex;
    wallMaterial.color.copy(mix(palette.ground, palette.ring, 0.09));
    rimFront.color.set(palette.ring);
    rimBack.color.copy(mix(palette.ground, palette.ring, 0.55));
    bandLines.color.set(palette.band);
    ticks.color.set(palette.tick);
    coreRimDashed.color.set(palette.ring);
    lineSolid.color.set(agent);
    lineDashed.color.set(agent);
    headMaterial.color.set(agent);
    // The glint: the agent's colour pushed towards the ink, so it reads against the line itself
    // (darker on Oat, lighter on Navy)
    glintMaterial.color.copy(mix(agent, palette.ink, darkGround() ? 0.45 : 0.35));
    packetMaterial.color.copy(glintMaterial.color);
    pingMaterial.color.set(agent);
    guardBar.color.set(palette.stop);
    guardOutline.color.set(palette.stop);
    const blockColour = model.block === "landed" ? palette.hit : palette.stop;
    blockFront.color.set(blockColour);
    blockSides.color.copy(mix(blockColour, palette.ground, 0.4));
    applyPulseColours();
  }

  function applySize(w: number, h: number): void {
    width = Math.max(1, Math.round(w));
    height = Math.max(1, Math.round(h));
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO));
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
  }

  /** The lens and distance for a dolly value: the front plane keeps its size ("meet" fit). */
  function placeCamera(): void {
    const half = HALF / Math.min(1, camera.aspect);
    const k = clamp(cam.dolly.value, 0, 1.2);
    const planDistance = half / Math.tan(rad(PLAN_FOV / 2));
    const restDistance = half / Math.tan(rad(REST_FOV / 2));
    const distance = Math.exp(Math.log(planDistance) + (Math.log(restDistance) - Math.log(planDistance)) * k);
    camera.fov = (2 * Math.atan(half / distance) * 180) / Math.PI;
    camera.near = Math.max(1, distance - 2 * VIEW);
    camera.far = distance + 3 * VIEW;
    camera.updateProjectionMatrix();
    const p = rad(cam.pitch.value);
    const y = rad(cam.yaw.value);
    camera.position.set(distance * Math.sin(y) * Math.cos(p), distance * Math.sin(p), distance * Math.cos(y) * Math.cos(p));
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
  }

  const tilting = () => !model.finished;
  const targetPitch = () => REST_PITCH - (tilting() ? pointer.y * POINTER_TILT : 0);
  const targetYaw = () => REST_YAW + (tilting() ? pointer.x * POINTER_TILT : 0);
  const springing = () =>
    cam.dolly.value !== 1 ||
    cam.pitch.value !== targetPitch() ||
    cam.yaw.value !== targetYaw() ||
    cam.dolly.velocity !== 0 ||
    cam.pitch.velocity !== 0 ||
    cam.yaw.velocity !== 0;
  const moving = () => springing() || tweens.some((t) => t.active);

  /** Hidden or off-screen nothing plays: every motion jumps to where it was going. */
  function settleAll(): void {
    for (const t of tweens) t.finish();
    Object.assign(cam.dolly, { value: 1, velocity: 0 });
    Object.assign(cam.pitch, { value: targetPitch(), velocity: 0 });
    Object.assign(cam.yaw, { value: targetYaw(), velocity: 0 });
    notePulse();
  }

  function notePulse(): void {
    const playing = glint.active || pingT.active;
    if (playing !== pulsing) {
      pulsing = playing;
      onPulse?.(playing);
    }
  }

  function frame(time: number): void {
    frameId = 0;
    if (disposed) return;
    const dt = lastTime ? Math.min(0.25, (time - lastTime) / 1000) : 1 / 60;
    lastTime = time;
    stepSpring(cam.dolly, 1, dt, 1e-4);
    stepSpring(cam.pitch, targetPitch(), dt, 0.02);
    stepSpring(cam.yaw, targetYaw(), dt, 0.02);
    const glintWas = glint.active;
    for (const t of tweens) t.step(time);
    // The glint reaches the head: the head sends one ring out
    if (glintWas && !glint.active) pingT.play(1, DUR[3], EASE_OUT, time, true, 0);
    notePulse();
    applyReach();
    applyPulseColours();
    placeCamera();
    renderer.render(scene, camera);
    dirty = false;
    if (!painted) {
      painted = true;
      onFirstFrame?.();
    }
    if (moving() && visible) request();
    else lastTime = 0;
  }

  function request(): void {
    dirty = true;
    if (!frameId && !disposed && visible) frameId = requestAnimationFrame(frame);
  }

  // Shader warm-up: every program variant (opaque solid and dashed fat lines, the transparent
  // ping, the basic mesh) is compiled and drawn once before the canvas is shown, so neither the
  // first frame nor a waiting run's dashes stall on a link. The materials are kept until
  // dispose(), so three never frees these programs.
  applySize(options.size[0], options.size[1]);
  const warm = new Scene();
  const unit = () => segments([0, 0, 0, 1, 0, 0]);
  const warmLines = [new LineSegments2(unit(), lineSolid), new LineSegments2(unit(), lineDashed), new LineSegments2(unit(), pingMaterial)];
  warmLines[1].computeLineDistances();
  const warmMesh = new Mesh(discGeometry(1), headMaterial);
  warm.add(...warmLines, warmMesh);
  placeCamera();
  renderer.compile(warm, camera);
  renderer.render(warm, camera);
  renderer.clear();
  applyModel();
  request();

  return {
    setModel(next) {
      if (pictureKey(next) === pictureKey(model)) {
        model = next;
        return;
      }
      model = next;
      applyModel();
      request();
    },
    setPalette(next) {
      palette = next;
      applyColours();
      request();
    },
    setSize(w, h) {
      const ratio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO);
      if (Math.round(w) === width && Math.round(h) === height && ratio === renderer.getPixelRatio()) return;
      applySize(w, h);
      request();
    },
    setVisible(next) {
      if (next === visible) return;
      visible = next;
      if (!next) {
        // Left mid-motion, the canvas holds a stale frame: draw the end state on return. At rest
        // it already shows it (a change made while hidden marks itself through request())
        const wasMoving = frameId !== 0 || moving();
        if (frameId) cancelAnimationFrame(frameId);
        frameId = 0;
        lastTime = 0;
        settleAll();
        if (wasMoving) dirty = true;
      } else if (dirty) {
        request();
      }
    },
    setPointer(x, y) {
      pointer.x = clamp(x, -1, 1);
      pointer.y = clamp(y, -1, 1);
      if (springing()) request();
    },
    pulse() {
      // Nothing is queued while hidden, and an event before the first frame is already drawn
      if (!animating()) return;
      const t = now();
      glint.play(1, DUR[3], LINEAR, t, true, 0);
      flash.play(0, DUR[2], EASE_OUT, t, true, 1);
      notePulse();
      request();
    },
    dispose() {
      disposed = true;
      if (frameId) cancelAnimationFrame(frameId);
      destroyRun();
      for (const [object] of statics) (object as Mesh).geometry.dispose();
      for (const object of [head, packet, ping, warmMesh, ...warmLines]) object.geometry.dispose();
      for (const m of [
        wallMaterial,
        coreMaterial,
        rimFront,
        rimBack,
        bandLines,
        ticks,
        coreRim,
        coreRimDashed,
        lineSolid,
        lineDashed,
        glintMaterial,
        packetMaterial,
        headMaterial,
        pingMaterial,
        guardBar,
        guardOutline,
        blockFront,
        blockSides,
      ]) {
        m.dispose();
      }
      renderer.dispose();
      context.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
