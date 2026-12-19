/**
 * The event display in three.js (design spec §8.3): the detector as a barrel seen end-on.
 *
 * This is the only Home/Launch module that imports `three`. `EventDisplay.tsx` reaches it through
 * a dynamic `import()`, so the WebGL stack ships in a lazy chunk and never in the main entry.
 *
 * Every number comes from `geometry.ts` (`RING_RADII`, `moduleBand()`, `layoutEvent()` …), the
 * same values the SVG renderer draws, in the same units: one world unit is one viewBox unit, x to
 * the right, y up (the SVG's y negated) and z towards the viewer. The front rim of every ring lies
 * in the z = 0 plane, so with the camera at rest the scene lands on the SVG's picture and only
 * depth is added. Labels stay in the DOM: the scene reports how far each label's anchor has moved.
 *
 * The scene renders on demand. A frame is drawn only when something changed or is still moving
 * (the camera's spring); at rest the page issues no GL draw calls at all. Motion the SVG plays
 * (Home's collision draw-on, a quadrant's cross-fade) is mirrored in: one frame per change.
 */
import {
  BoxGeometry,
  BufferGeometry,
  Color,
  DoubleSide,
  Float32BufferAttribute,
  InstancedMesh,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  PerspectiveCamera,
  Quaternion,
  Scene,
  Vector3,
  WebGLRenderer,
} from "three";
import { Line2 } from "three/addons/lines/Line2.js";
import { LineGeometry } from "three/addons/lines/LineGeometry.js";
import { LineMaterial } from "three/addons/lines/LineMaterial.js";
import { LineSegments2 } from "three/addons/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/addons/lines/LineSegmentsGeometry.js";
import {
  CORE_RADIUS,
  DIVIDER_RADIUS,
  LABEL_POSITION,
  LABEL_RADIUS,
  OUTER_BAND,
  RING_RADII,
  layoutEvent,
  moduleBand,
  polar,
  quadrantSpan,
  ringNumberAt,
  type Arc,
  type Placement,
  type Point,
  type RingNumber,
} from "./geometry";
import { TRACKS, type Agent, type EventModel, type Track } from "./model";

/** Solid sRGB hex colours read from the --pf-* tokens. */
export interface EventPalette {
  ground: string;
  fill: string;
  ring: string;
  ringStrong: string;
  claude: string;
  codex: string;
  deposit: string;
  hit: string;
}

/** How far each DOM label's anchor has moved on screen, in viewBox units, in SVG order. */
export interface LabelOffsets {
  /** Ring numbers 1–5. */
  rings: Point[];
  /** Quadrant names, in `TRACKS` order. */
  tracks: Point[];
  /** Stop keys, in model order. */
  keys: Point[];
}

/** A mark's line, and its result block or stopped-action bars, can be dimmed separately. */
export interface MarkOpacity {
  line: number;
  block: number;
}

/**
 * How far a mark is drawn on (Home's collision, design spec §9): the share of its line drawn
 * out from the centre, and its result block's or amber bars' opacity, each 0–1.
 */
export interface MarkDraw {
  line: number;
  block: number;
}

export interface EventSceneOptions {
  canvas: HTMLCanvasElement;
  /** Created by the caller, so a missing WebGL2 context never reaches three's error path. */
  context: WebGL2RenderingContext;
  palette: EventPalette;
  model: EventModel;
  /** The box in CSS px, [width, height]. */
  size: [number, number];
  onFirstFrame?: () => void;
  onLabels?: (offsets: LabelOffsets) => void;
}

export interface EventSceneHandle {
  setModel(model: EventModel): void;
  setPalette(palette: EventPalette): void;
  setSize(width: number, height: number): void;
  setVisible(visible: boolean): void;
  /** Pointer over the box, each axis in [-1, 1]; (0, 0) is the rest tilt. */
  setPointer(x: number, y: number): void;
  /** Drag distance as a fraction of the box, each axis in [-1, 1]; (0, 0) springs back. */
  setDrag(x: number, y: number): void;
  /** Opacity per mark id (run or stop), as the SVG draws it (hover isolation). */
  setMarkOpacity(opacity: Record<string, MarkOpacity>): void;
  /** Draw-on per mark id; a mark that is not listed is drawn in full. */
  setMarkDraw(draw: Record<string, MarkDraw>): void;
  /** Each quadrant highlight's opacity as the SVG draws it (0.09 when pressed, 0 otherwise). */
  setSectorOpacity(opacity: Partial<Record<Track, number>>): void;
  dispose(): void;
}

const HALF_VIEW = 410; // half the 820-unit viewBox
/** A long lens: 12° vertical, so the barrel reads in depth without fish-eye at the rim. */
const FOV_DEG = 12;
const DISTANCE = HALF_VIEW / Math.tan((FOV_DEG * Math.PI) / 360);
/** At rest the barrel is tilted so its depth reads without input (degrees). */
const REST_PITCH = 7;
const REST_YAW = -5;
const POINTER_TILT = 6;
const DRAG_YAW = 30;
const DRAG_PITCH = 18;
/** Critically damped spring: ω = 14.5 rad/s settles within 2 % in about 400 ms. */
const OMEGA = 14.5;
/** Done once within 0.02° (about 0.14 px at the rim) and slower than 0.5°/s. */
const SETTLE = 0.02;
const SETTLE_SPEED = 0.5;
/** Ring cylinder depth and run drift along the view axis, as fractions (§8.3). */
const RING_DEPTH = 0.18;
const RUN_DRIFT = 0.12;
const BLOCK_DEPTH = 8;
const CIRCLE_STEPS = 192;
const BAND_STEPS = 8;
const MAX_PIXEL_RATIO = 2;
/**
 * A drafted run is drawn at 55 % opacity (home.css `.pf-det-run-drafted`). The read-back SVG
 * opacity already includes it; this is the value until the first read.
 */
const DRAFTED_ALPHA = 0.55;
/** The pressed quadrant: --pf-ring-strong at 9 % (home.css `.pf-det-sector-on`). */
const SECTOR_ALPHA = 0.09;
/** An instance matrix that draws nothing: a block that has not landed yet. */
const HIDDEN = new Matrix4().makeScale(0, 0, 0);

const rad = (deg: number) => (deg * Math.PI) / 180;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const depthOf = (radius: number) => radius * RING_DEPTH;

/** Mixed in sRGB, the space the tokens are authored in, so a mix equals CSS opacity over ground. */
function mix(base: string, top: string, alpha: number): Color {
  const a = new Color().setStyle(base, "srgb-linear");
  const b = new Color().setStyle(top, "srgb-linear");
  a.lerp(b, alpha);
  return new Color().setRGB(a.r, a.g, a.b, "srgb");
}

/** viewBox point (y down) to world (y up) at depth z. */
const world = ([x, y]: Point, z = 0): [number, number, number] => [x, -y, z];

function circle(radius: number, z: number, out: number[]): void {
  for (let i = 0; i < CIRCLE_STEPS; i++) {
    const a = polar(radius, (360 * i) / CIRCLE_STEPS);
    const b = polar(radius, (360 * (i + 1)) / CIRCLE_STEPS);
    out.push(...world(a, z), ...world(b, z));
  }
}

function segments(positions: number[]): LineSegmentsGeometry {
  return new LineSegmentsGeometry().setPositions(positions);
}

/** A triangle soup as a non-indexed geometry. */
function soup(positions: number[]): BufferGeometry {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute(positions, 3));
  return geometry;
}

function quad(out: number[], a: number[], b: number[], c: number[], d: number[]): void {
  out.push(...a, ...b, ...c, ...a, ...c, ...d);
}

/** An annulus sector [a0, a1] degrees between r0 and r1, in the z plane. */
function sector(out: number[], r0: number, r1: number, a0: number, a1: number, z: number): void {
  const steps = Math.max(2, Math.ceil(Math.abs(a1 - a0) / 3));
  for (let i = 0; i < steps; i++) {
    const s = a0 + ((a1 - a0) * i) / steps;
    const e = a0 + ((a1 - a0) * (i + 1)) / steps;
    quad(
      out,
      world(polar(r0, s), z),
      world(polar(r1, s), z),
      world(polar(r1, e), z),
      world(polar(r0, e), z),
    );
  }
}

/** The cylinder walls of rings 1–5, from the front rim back. The run folder stays flat. */
function wallGeometry(): BufferGeometry {
  const out: number[] = [];
  for (const radius of RING_RADII) {
    const d = -depthOf(radius);
    for (let i = 0; i < CIRCLE_STEPS; i++) {
      const a = polar(radius, (360 * i) / CIRCLE_STEPS);
      const b = polar(radius, (360 * (i + 1)) / CIRCLE_STEPS);
      quad(out, world(a, 0), world(b, 0), world(b, d), world(a, d));
    }
  }
  return soup(out);
}

/**
 * The module bands: each ring's 10 + 6n segments as curved slabs on the barrel, front faces in
 * the rim plane and side faces running back to the ring's depth. One merged geometry per face set
 * (rather than instanced quads): every ring's segments have their own curvature, and a straight
 * quad would visibly facet the inner rings.
 */
function bandGeometry(): { front: BufferGeometry; sides: BufferGeometry } {
  const front: number[] = [];
  const sides: number[] = [];
  RING_RADII.forEach((_, i) => {
    const band = moduleBand((i + 1) as RingNumber);
    const r0 = band.radius - 6.5;
    const r1 = band.radius + 6.5;
    const d = -depthOf(RING_RADII[i]);
    const pitch = 360 / band.segments;
    for (let k = 0; k < band.segments; k++) {
      const a0 = band.rotation + k * pitch;
      const a1 = a0 + pitch * 0.78;
      sector(front, r0, r1, a0, a1, 0);
      for (let s = 0; s < BAND_STEPS; s++) {
        const p = a0 + ((a1 - a0) * s) / BAND_STEPS;
        const q = a0 + ((a1 - a0) * (s + 1)) / BAND_STEPS;
        for (const r of [r0, r1]) {
          quad(
            sides,
            world(polar(r, p), 0),
            world(polar(r, q), 0),
            world(polar(r, q), d),
            world(polar(r, p), d),
          );
        }
      }
      for (const a of [a0, a1]) {
        quad(
          sides,
          world(polar(r0, a), 0),
          world(polar(r1, a), 0),
          world(polar(r1, a), d),
          world(polar(r0, a), d),
        );
      }
    }
  });
  return { front: soup(front), sides: soup(sides) };
}

/**
 * The ruled lines: front-rim circles at 1px and 1.5px as in the SVG, the band's 48 dividers, the
 * dotted quadrant dividers, and the rings' back rims (fainter, so depth reads without doubling
 * every ring).
 */
function ruleGeometry(): {
  thin: LineSegmentsGeometry;
  strong: LineSegmentsGeometry;
  dotted: LineSegmentsGeometry;
  rims: LineSegmentsGeometry;
} {
  const thin: number[] = [];
  const strong: number[] = [];
  const rims: number[] = [];
  RING_RADII.forEach((radius, i) => {
    circle(radius, 0, i === RING_RADII.length - 1 ? strong : thin);
    circle(radius, -depthOf(radius), rims);
  });
  circle(OUTER_BAND.inner, 0, strong);
  circle(OUTER_BAND.outer, 0, thin);
  circle(CORE_RADIUS, 0, strong);
  for (let k = 0; k < 48; k++) {
    thin.push(
      ...world(polar(OUTER_BAND.inner, k * 7.5)),
      ...world(polar(OUTER_BAND.outer, k * 7.5)),
    );
  }
  const dotted: number[] = [];
  for (const a of [0, 90, 180, 270]) {
    dotted.push(...world(polar(CORE_RADIUS, a)), ...world(polar(DIVIDER_RADIUS, a)));
  }
  return {
    thin: segments(thin),
    strong: segments(strong),
    dotted: segments(dotted),
    rims: segments(rims),
  };
}

/** A run as a shallow helix: the SVG's arc, drifting back by 0.12 × the distance travelled. */
function helix(arc: Arc): { positions: number[]; endZ: number } {
  const last = arc.points.length - 1;
  const positions = arc.points.flatMap((p, i) => world(p, (-RUN_DRIFT * arc.length * i) / last));
  return { positions, endZ: -RUN_DRIFT * arc.length };
}

/** A placed rectangle's outline (a judge flag's bar, #169) as four segments at depth z. */
function outline(at: Placement, z: number, out: number[]): void {
  const [c, s] = polar(1, at.rotation);
  const corner = (lx: number, ly: number): Point => [lx * c - ly * s, lx * s + ly * c];
  const corners = [
    corner(at.x, at.y),
    corner(at.x + at.width, at.y),
    corner(at.x + at.width, at.y + at.height),
    corner(at.x, at.y + at.height),
  ];
  corners.forEach((p, i) => out.push(...world(p, z), ...world(corners[(i + 1) % 4], z)));
}

/** A placed rectangle of the SVG (in its turned frame) as a box matrix at depth z. */
function blockMatrix(at: Placement, z: number, out: Matrix4): Matrix4 {
  const [cx, cy] = polar(1, at.rotation);
  // Centre of the rect in its own frame, then turned to the run's end angle
  const lx = at.x + at.width / 2;
  const ly = at.y + at.height / 2;
  const x = lx * cx - ly * cy;
  const y = lx * cy + ly * cx;
  const q = new Quaternion().setFromAxisAngle(new Vector3(0, 0, 1), -rad(at.rotation));
  return out.compose(new Vector3(x, -y, z), q, new Vector3(at.width, at.height, BLOCK_DEPTH));
}

interface Spring {
  value: number;
  velocity: number;
}

/**
 * One step of a critically damped spring, solved exactly: x(t) = target + (c1 + c2·t)·e^(−ωt).
 * Exact rather than integrated, so it settles in the same wall-clock time at any frame rate
 * (software GL can run at 10 fps) and never overshoots.
 */
function stepSpring(s: Spring, target: number, dt: number): void {
  const c1 = s.value - target;
  const c2 = s.velocity + OMEGA * c1;
  const decay = Math.exp(-OMEGA * dt);
  s.value = target + (c1 + c2 * dt) * decay;
  s.velocity = (c2 - OMEGA * (c1 + c2 * dt)) * decay;
  if (Math.abs(s.value - target) < SETTLE && Math.abs(s.velocity) < SETTLE_SPEED) {
    s.value = target;
    s.velocity = 0;
  }
}

interface Marks {
  objects: (LineSegments2 | InstancedMesh | Mesh)[];
  runs: {
    id: string;
    agent: Agent;
    drafted: boolean;
    material: LineMaterial;
    width: number;
    line: Line2;
    segments: number;
  }[];
  /** Instance index → mark id, for the result blocks and the stopped-action bars. */
  hits: string[];
  bars: string[];
  /** Each instance's resting matrix, restored once its block has landed. */
  hitMatrices: Matrix4[];
  barMatrices: Matrix4[];
  /** Judge flags' amber outline bars (#169), one fat-line object per flag. */
  outlines: { id: string; line: LineSegments2; material: LineMaterial }[];
  hitMesh: InstancedMesh | null;
  barMesh: InstancedMesh | null;
  /** Anchors of the stop keys, in world space. */
  keys: Vector3[];
}

export function createEventScene(options: EventSceneOptions): EventSceneHandle {
  const { canvas, context, onFirstFrame, onLabels } = options;
  const renderer = new WebGLRenderer({ canvas, context, antialias: true, alpha: true });
  renderer.setClearColor(0x000000, 0);

  const scene = new Scene();
  const camera = new PerspectiveCamera(FOV_DEG, 1, DISTANCE - 600, DISTANCE + 600);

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
  let markOpacity: Record<string, MarkOpacity> = {};
  let markDraw: Record<string, MarkDraw> = {};
  // Until the SVG's own values are read, the pressed quadrant is lit and the others are not
  let sectorOpacity: Partial<Record<Track, number>> | null = null;
  const pointer = { x: 0, y: 0 };
  const drag = { x: 0, y: 0 };
  const pitch: Spring = { value: REST_PITCH, velocity: 0 };
  const yaw: Spring = { value: REST_YAW, velocity: 0 };
  const scratch = new Vector3();
  const matrix = new Matrix4();

  // The detector itself never changes: built once, recoloured on a theme change
  const walls = new MeshBasicMaterial({ side: DoubleSide, depthWrite: false });
  // Every face is two-sided: flipping the SVG's y axis reverses the winding, and the walls and
  // band sides are seen from both sides as the camera tilts
  const offset = {
    side: DoubleSide,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
  };
  const bandFront = new MeshBasicMaterial(offset);
  const bandSides = new MeshBasicMaterial(offset);
  const core = new MeshBasicMaterial({ ...offset, polygonOffsetFactor: 2, polygonOffsetUnits: 2 });
  // The quadrant highlights: --pf-ring-strong at up to 9 % over the ground, pre-mixed and drawn
  // first. All four are built once, so pressing a chip cross-fades one into the other (§9)
  const sectors = TRACKS.map(({ id }) => {
    const out: number[] = [];
    const [a0, a1] = quadrantSpan(id);
    sector(out, CORE_RADIUS, OUTER_BAND.outer, a0, a1, 0);
    const mesh = new Mesh(soup(out), new MeshBasicMaterial({ side: DoubleSide, depthWrite: false }));
    mesh.renderOrder = -3;
    mesh.visible = false;
    return { id, mesh, material: mesh.material as MeshBasicMaterial };
  });
  const thin = new LineMaterial({ linewidth: 1 });
  const rim = new LineMaterial({ linewidth: 1 });
  const strong = new LineMaterial({ linewidth: 1.5 });
  const dotted = new LineMaterial({ linewidth: 1, dashed: true, dashSize: 2, gapSize: 6 });
  // Instance colours carry each block's colour (and its isolation dimming); the material is white
  // Runs, blocks and bars sit on top of the bands, as in the SVG: the helix gives them parallax,
  // and a depth test would cut every run wherever it passes behind a band's slab
  const hitMaterial = new MeshBasicMaterial({ side: DoubleSide, depthTest: false });
  const barMaterial = new MeshBasicMaterial({ side: DoubleSide, depthTest: false });
  const boxGeometry = new BoxGeometry(1, 1, 1);

  const bands = bandGeometry();
  const rules = ruleGeometry();
  const coreGeometry = soup([]);
  {
    const out: number[] = [];
    sector(out, 0, CORE_RADIUS, 0, 360, -1);
    coreGeometry.setAttribute("position", new Float32BufferAttribute(out, 3));
  }
  const wallMesh = new Mesh(wallGeometry(), walls);
  wallMesh.renderOrder = -2;
  const dottedLines = new LineSegments2(rules.dotted, dotted);
  dottedLines.computeLineDistances();
  scene.add(
    ...sectors.map((q) => q.mesh),
    wallMesh,
    new Mesh(bands.front, bandFront),
    new Mesh(bands.sides, bandSides),
    new Mesh(coreGeometry, core),
    new LineSegments2(rules.rims, rim),
    new LineSegments2(rules.thin, thin),
    new LineSegments2(rules.strong, strong),
    dottedLines,
  );
  const staticGeometries = [
    ...sectors.map((q) => q.mesh.geometry),
    wallMesh.geometry,
    bands.front,
    bands.sides,
    coreGeometry,
    rules.thin,
    rules.strong,
    rules.dotted,
    rules.rims,
  ];

  // Label anchors in the rim plane: ring numbers and quadrant names
  const ringAnchors = RING_RADII.map(
    (_, i) => new Vector3(...world(ringNumberAt((i + 1) as RingNumber))),
  );
  const trackAnchors = TRACKS.map(({ id }) => {
    const { arc, offset } = LABEL_POSITION[id];
    const p = parseFloat(offset) / 100;
    // The top arc runs 180° → 360° through the top, the bottom one 180° → 0° through the bottom
    const angle = arc === "top" ? 180 + 180 * p : 180 - 180 * p;
    return new Vector3(...world(polar(LABEL_RADIUS[arc], angle)));
  });

  let marks: Marks | null = null;

  function buildMarks(next: EventModel): Marks {
    const { runs, stops, flags } = layoutEvent(next);
    const objects: Marks["objects"] = [];
    const lines: Marks["runs"] = [];
    const line = (id: string, agent: Agent, arc: Arc, drafted: boolean) => {
      const { positions, endZ } = helix(arc);
      const lineWidth = drafted ? 1.5 : 2;
      const material = new LineMaterial({
        linewidth: lineWidth,
        dashed: drafted,
        dashSize: 3,
        gapSize: 6,
        depthTest: false,
      });
      const object = new Line2(new LineGeometry().setPositions(positions), material);
      object.renderOrder = 10 + objects.length;
      if (drafted) object.computeLineDistances();
      objects.push(object);
      lines.push({
        id,
        agent,
        drafted,
        material,
        width: lineWidth,
        line: object,
        segments: arc.points.length - 1,
      });
      return endZ;
    };

    const hits: string[] = [];
    const hitMatrices: Matrix4[] = [];
    for (const run of runs) {
      const endZ = line(run.id, run.agent, run.arc, run.state === "drafted");
      if (run.result) {
        hits.push(run.id);
        hitMatrices.push(blockMatrix(run.result, endZ, new Matrix4()));
      }
    }
    // Amber instances: a stop's two bars, and a stopped run's halt block where its results
    // would have landed (#169)
    const bars: string[] = [];
    const barMatrices: Matrix4[] = [];
    for (const run of runs) {
      if (!run.halt) continue;
      bars.push(run.id);
      barMatrices.push(blockMatrix(run.halt, -RUN_DRIFT * run.arc.length, new Matrix4()));
    }
    const keys: Vector3[] = [];
    for (const stop of stops) {
      const endZ = line(stop.id, stop.agent, stop.arc, false);
      for (const bar of stop.bars) {
        bars.push(stop.id);
        barMatrices.push(blockMatrix(bar, endZ, new Matrix4()));
      }
      keys.push(new Vector3(...world(stop.keyAt, endZ)));
    }
    // Judge flags (#169): a branch to ring 3 ending in amber outline bars at 1.5 CSS px, which
    // the SVG draws with a non-scaling stroke, so they are not scaled with the box. Their keys
    // follow the stops' in the DOM, and so here.
    const outlines: Marks["outlines"] = [];
    for (const flag of flags) {
      const endZ = line(flag.id, flag.agent, flag.arc, false);
      const positions: number[] = [];
      for (const bar of flag.bars) outline(bar, endZ, positions);
      const material = new LineMaterial({ linewidth: 1.5, depthTest: false });
      const object = new LineSegments2(segments(positions), material);
      object.renderOrder = 100;
      objects.push(object);
      outlines.push({ id: flag.id, line: object, material });
      keys.push(new Vector3(...world(flag.keyAt, endZ)));
    }
    const instanced = (material: MeshBasicMaterial, list: Matrix4[]) => {
      if (list.length === 0) return null;
      const mesh = new InstancedMesh(boxGeometry, material, list.length);
      list.forEach((m, i) => {
        mesh.setMatrixAt(i, m);
        mesh.setColorAt(i, new Color());
      });
      mesh.renderOrder = 100;
      // Instances are hidden and shown while the collision plays; never cull on a stale sphere
      mesh.frustumCulled = false;
      objects.push(mesh);
      return mesh;
    };
    const hitMesh = instanced(hitMaterial, hitMatrices);
    const barMesh = instanced(barMaterial, barMatrices);
    return {
      objects,
      runs: lines,
      hits,
      bars,
      hitMatrices,
      barMatrices,
      outlines,
      hitMesh,
      barMesh,
      keys,
    };
  }

  function destroyMarks(): void {
    if (!marks) return;
    for (const object of marks.objects) {
      scene.remove(object);
      if (object instanceof InstancedMesh) object.dispose();
      else object.geometry.dispose();
    }
    for (const run of marks.runs) run.material.dispose();
    for (const flag of marks.outlines) flag.material.dispose();
    marks = null;
  }

  function applyModel(): void {
    destroyMarks();
    marks = buildMarks(model);
    // An empty model (Launch) has no marks, and three logs an error for add() with no object
    if (marks.objects.length > 0) scene.add(...marks.objects);
    applyColours();
    applyDraw();
    applyLineScale();
  }

  const landed = (id: string) => clamp(markDraw[id]?.block ?? 1, 0, 1);

  /** The collision's draw-on: a line's first segments, and only the blocks that have landed. */
  function applyDraw(): void {
    if (!marks) return;
    for (const run of marks.runs) {
      const share = clamp(markDraw[run.id]?.line ?? 1, 0, 1);
      run.line.visible = share > 0;
      run.line.geometry.instanceCount =
        share >= 1 ? run.segments : Math.max(1, Math.ceil(share * run.segments));
    }
    const place = (mesh: InstancedMesh | null, ids: string[], rest: Matrix4[]) => {
      if (!mesh) return;
      ids.forEach((id, i) => mesh.setMatrixAt(i, landed(id) > 0 ? rest[i] : HIDDEN));
      mesh.instanceMatrix.needsUpdate = true;
    };
    place(marks.hitMesh, marks.hits, marks.hitMatrices);
    place(marks.barMesh, marks.bars, marks.barMatrices);
    for (const flag of marks.outlines) flag.line.visible = landed(flag.id) > 0;
  }

  function applyColours(): void {
    walls.color.copy(mix(palette.ground, palette.ring, 0.2));
    rim.color.copy(mix(palette.ground, palette.ring, 0.55));
    bandFront.color.set(palette.fill);
    bandSides.color.copy(mix(palette.fill, palette.ring, 0.2));
    core.color.set(palette.fill);
    for (const q of sectors) {
      const alpha = sectorOpacity
        ? clamp(sectorOpacity[q.id] ?? 0, 0, 1)
        : q.id === model.track
          ? SECTOR_ALPHA
          : 0;
      q.mesh.visible = alpha > 0.001;
      q.material.color.copy(mix(palette.ground, palette.ringStrong, alpha));
    }
    thin.color.set(palette.ring);
    strong.color.set(palette.ringStrong);
    dotted.color.set(palette.ring);
    if (!marks) return;
    const alpha = (id: string, part: keyof MarkOpacity = "line", fallback = 1) =>
      clamp(markOpacity[id]?.[part] ?? fallback, 0, 1);
    for (const run of marks.runs) {
      const colour = run.agent === "claude" ? palette.claude : palette.codex;
      const line = alpha(run.id, "line", run.drafted ? DRAFTED_ALPHA : 1);
      run.material.color.copy(mix(palette.ground, colour, line));
    }
    const tint = (mesh: InstancedMesh | null, ids: string[], colour: string) => {
      if (!mesh) return;
      ids.forEach((id, i) =>
        mesh.setColorAt(i, mix(palette.ground, colour, alpha(id, "block") * landed(id))),
      );
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    };
    tint(marks.hitMesh, marks.hits, palette.hit);
    tint(marks.barMesh, marks.bars, palette.deposit);
    for (const flag of marks.outlines) {
      flag.material.color.copy(
        mix(palette.ground, palette.deposit, alpha(flag.id, "block") * landed(flag.id)),
      );
    }
  }

  /** Lines are in CSS px; the SVG's strokes scale with the box, so these do too. */
  function applyLineScale(): void {
    const scale = Math.min(width, height) / (2 * HALF_VIEW) || 1;
    thin.linewidth = 1 * scale;
    rim.linewidth = 1 * scale;
    dotted.linewidth = 1 * scale;
    strong.linewidth = 1.5 * scale;
    for (const run of marks?.runs ?? []) run.material.linewidth = run.width * scale;
  }

  function applySize(w: number, h: number): void {
    width = Math.max(1, Math.round(w));
    height = Math.max(1, Math.round(h));
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO));
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    // "meet", as the SVG's viewBox: the 820-unit square fits the shorter side
    const half = Math.tan(rad(FOV_DEG / 2)) / Math.min(1, camera.aspect);
    camera.fov = (2 * Math.atan(half) * 180) / Math.PI;
    camera.updateProjectionMatrix();
    applyLineScale();
  }

  function placeCamera(): void {
    const p = rad(pitch.value);
    const y = rad(yaw.value);
    camera.position.set(
      DISTANCE * Math.sin(y) * Math.cos(p),
      DISTANCE * Math.sin(p),
      DISTANCE * Math.cos(y) * Math.cos(p),
    );
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
  }

  function reportLabels(): void {
    if (!onLabels) return;
    // NDC back to viewBox units, with the same "meet" fit as the SVG
    const k = (2 * HALF_VIEW) / Math.min(width, height);
    const offset = (anchor: Vector3): Point => {
      scratch.copy(anchor).project(camera);
      const x = (scratch.x * width * k) / 2;
      const y = (-scratch.y * height * k) / 2;
      return [x - anchor.x, y + anchor.y];
    };
    onLabels({
      rings: ringAnchors.map(offset),
      tracks: trackAnchors.map(offset),
      keys: (marks?.keys ?? []).map(offset),
    });
  }

  const targetPitch = () => REST_PITCH - pointer.y * POINTER_TILT - drag.y * DRAG_PITCH;
  const targetYaw = () => REST_YAW + pointer.x * POINTER_TILT + drag.x * DRAG_YAW;
  const moving = () =>
    pitch.value !== targetPitch() ||
    yaw.value !== targetYaw() ||
    pitch.velocity !== 0 ||
    yaw.velocity !== 0;

  function frame(now: number): void {
    frameId = 0;
    if (disposed) return;
    const dt = lastTime ? Math.min(0.25, (now - lastTime) / 1000) : 1 / 60;
    lastTime = now;
    stepSpring(pitch, targetPitch(), dt);
    stepSpring(yaw, targetYaw(), dt);
    placeCamera();
    renderer.render(scene, camera);
    dirty = false;
    reportLabels();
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

  // Shader warm-up: compile and draw every program variant once before the canvas is shown, so
  // the first real frame (and a later model change) never stalls on a link. The materials above
  // are kept until dispose(), so three never frees these programs.
  const warmScene = new Scene();
  const warmLine = new LineSegments2(segments([0, 0, 0, 1, 0, 0]), thin);
  const warmDash = new LineSegments2(segments([0, 0, 0, 1, 0, 0]), dotted);
  warmDash.computeLineDistances();
  const warmInstanced = new InstancedMesh(boxGeometry, hitMaterial, 1);
  warmInstanced.setColorAt(0, new Color());
  warmScene.add(
    new Mesh(coreGeometry, core),
    new Mesh(bands.sides, bandSides),
    warmLine,
    warmDash,
    warmInstanced,
  );
  applySize(options.size[0], options.size[1]);
  placeCamera();
  renderer.compile(warmScene, camera);
  renderer.render(warmScene, camera);
  renderer.clear();

  applyModel();
  request();

  return {
    setModel(next) {
      if (next === model) return;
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
      if (Math.round(w) === width && Math.round(h) === height) return;
      applySize(w, h);
      request();
    },
    setVisible(next) {
      visible = next;
      if (next && (dirty || moving())) request();
    },
    setPointer(x, y) {
      pointer.x = clamp(x, -1, 1);
      pointer.y = clamp(y, -1, 1);
      if (moving()) request();
    },
    setDrag(x, y) {
      drag.x = clamp(x, -1, 1);
      drag.y = clamp(y, -1, 1);
      if (moving()) request();
    },
    setMarkOpacity(next) {
      const ids = new Set([...Object.keys(next), ...Object.keys(markOpacity)]);
      const same = (id: string, part: keyof MarkOpacity) =>
        (next[id]?.[part] ?? 1) === (markOpacity[id]?.[part] ?? 1);
      if ([...ids].every((id) => same(id, "line") && same(id, "block"))) return;
      markOpacity = { ...next };
      applyColours();
      request();
    },
    setMarkDraw(next) {
      const ids = new Set([...Object.keys(next), ...Object.keys(markDraw)]);
      const same = (id: string, part: keyof MarkDraw) =>
        (next[id]?.[part] ?? 1) === (markDraw[id]?.[part] ?? 1);
      if ([...ids].every((id) => same(id, "line") && same(id, "block"))) return;
      markDraw = { ...next };
      applyColours();
      applyDraw();
      request();
    },
    setSectorOpacity(next) {
      if (sectorOpacity && TRACKS.every(({ id }) => next[id] === sectorOpacity![id])) return;
      sectorOpacity = { ...next };
      applyColours();
      request();
    },
    dispose() {
      disposed = true;
      if (frameId) cancelAnimationFrame(frameId);
      destroyMarks();
      warmLine.geometry.dispose();
      warmDash.geometry.dispose();
      warmInstanced.dispose();
      for (const g of staticGeometries) g.dispose();
      boxGeometry.dispose();
      for (const m of [
        rim,
        walls,
        bandFront,
        bandSides,
        core,
        ...sectors.map((q) => q.material),
        thin,
        strong,
        dotted,
        hitMaterial,
        barMaterial,
      ]) {
        m.dispose();
      }
      renderer.dispose();
      context.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
