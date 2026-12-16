/**
 * Three.js renderer for the Factory Topology strip.
 *
 * This is the only module that imports `three`. `FactoryCanvas3D.tsx` reaches it through a
 * dynamic `import()`, so the whole WebGL stack ships as one lazy chunk.
 *
 * The scene is deliberately GPU-light: a few dozen fat-line segments and low-poly solids, no
 * textures, no lights, no post-processing. It renders on demand and only keeps a
 * `requestAnimationFrame` loop alive while something is actually moving — work flowing along a
 * link, or the camera easing after the pointer. A paused or offline worker, reduced motion, or
 * an off-screen strip all bring the loop to a full stop.
 *
 * Geometry is placed so that, with the camera at rest, every node projects onto the exact CSS
 * pixel `layoutTopology()` gave it. Depth therefore shows up as parallax and foreshortening,
 * never as drift away from the HTML labels.
 */
import {
  BoxGeometry,
  type BufferGeometry,
  Color,
  EdgesGeometry,
  Group,
  IcosahedronGeometry,
  InstancedInterleavedBuffer,
  InterleavedBufferAttribute,
  Mesh,
  MeshBasicMaterial,
  type Object3D,
  OctahedronGeometry,
  PerspectiveCamera,
  Scene,
  SphereGeometry,
  Vector3,
  WebGLRenderer,
} from "three";
import { Line2 } from "three/addons/lines/Line2.js";
import { LineGeometry } from "three/addons/lines/LineGeometry.js";
import { LineMaterial } from "three/addons/lines/LineMaterial.js";
import { LineSegments2 } from "three/addons/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/addons/lines/LineSegmentsGeometry.js";
import {
  branchJunctionX,
  branchPoints,
  type FabricTone,
  type PlacedNode,
  type PlacedTopology,
} from "./factoryTopology";

/** Solid sRGB hex colours read from the theme tokens. */
export interface FabricPalette {
  surface: string;
  ink: string;
  idle: string;
  link: string;
  /** Colour of work in motion: packets and the hub's orbit ring while the worker is live. */
  flow: string;
  ok: string;
  warn: string;
  err: string;
}

export interface FabricSceneOptions {
  canvas: HTMLCanvasElement;
  /** Created by the caller, so a missing WebGL2 context never reaches three's error path. */
  context: WebGL2RenderingContext;
  palette: FabricPalette;
  reducedMotion: boolean;
  /** Reports how far (CSS px) a node has drifted from its laid-out spot while the camera moves. */
  onNodeDrift?: (id: string, dx: number, dy: number) => void;
  onFirstFrame?: () => void;
}

export interface FabricSceneHandle {
  setModel(model: PlacedTopology): void;
  setPalette(palette: FabricPalette): void;
  setReducedMotion(reduced: boolean): void;
  setVisible(visible: boolean): void;
  /** Pointer position over the strip, each axis in [-1, 1]; (0, 0) recentres the camera. */
  setPointer(x: number, y: number): void;
  dispose(): void;
}

/**
 * A long lens. The strip is ~8:1, so a normal field of view would smear nodes near the left and
 * right edges; at 3° vertical the horizontal half-angle stays near 11° and solids keep their
 * shape, while `DEPTH` is still deep enough for parallax and ~12% foreshortening between rows.
 */
const FOV_DEG = 3;
const CAMERA_DISTANCE = 110;
/** World depth of the far (services) and near (runs) rows either side of the hub plane. */
const DEPTH = 13;
const PARALLAX_X = 1.5;
const PARALLAX_Y = 0.55;
const PACKET_SPEED = 72; // CSS px per second along a link
const MAX_PIXEL_RATIO = 2;
const SETTLE = 0.002;

interface Spinner {
  object: Object3D;
  baseY: number;
  speed: number;
}

interface Track {
  points: Vector3[];
  /** Cumulative on-screen length (CSS px) at each point. */
  lengths: number[];
  total: number;
  phase: number;
  packets: Object3D[];
}

interface Anchor {
  id: string;
  x: number;
  y: number;
  world: Vector3;
}

interface Graph {
  root: Group;
  spinners: Spinner[];
  tracks: Track[];
  anchors: Anchor[];
  ring: Object3D;
  ringMaterial: LineMaterial;
  disposables: { dispose(): void }[];
}

function mix(a: string, b: string, amount: number): Color {
  // Mixed in sRGB (the space the tokens are authored in) so tints match their CSS equivalents
  const ca = new Color().setStyle(a, "srgb-linear");
  const cb = new Color().setStyle(b, "srgb-linear");
  ca.lerp(cb, amount);
  return new Color().setRGB(ca.r, ca.g, ca.b, "srgb");
}

function smooth(t: number): number {
  const c = Math.min(1, Math.max(0, t));
  return c * c * (3 - 2 * c);
}

/** No work moves while the worker is paused or offline: the scene rests and warns its ring. */
function atRest(model: PlacedTopology | null): boolean {
  return Boolean(model && (model.paused || model.offline));
}

function damp(current: number, target: number, rate: number, dt: number): number {
  const next = current + (target - current) * (1 - Math.exp(-rate * dt));
  return Math.abs(target - next) < SETTLE ? target : next;
}

export function createFabricScene(options: FabricSceneOptions): FabricSceneHandle {
  const { canvas, context, onNodeDrift, onFirstFrame } = options;
  const renderer = new WebGLRenderer({ canvas, context, antialias: true, alpha: true });
  renderer.setClearColor(0x000000, 0);

  const scene = new Scene();
  const camera = new PerspectiveCamera(FOV_DEG, 1, 20, 220);
  camera.position.set(0, 0, CAMERA_DISTANCE);
  const tanHalfFov = Math.tan((FOV_DEG * Math.PI) / 360);

  // Shader warm-up. three.js frees a GL program when the last material using it is disposed, so
  // a topology rebuild (dispose graph → build graph) would otherwise recompile every shader — a
  // visible stall, ~100ms under software GL. One material per shader variant is compiled and
  // drawn once here (drivers finish building a pipeline on its first draw), before the canvas
  // is ever shown, and kept alive until dispose().
  const warmGeometry = new LineGeometry().setPositions([0, 0, 0, 1, 0, 0]);
  const warmSolid = new BoxGeometry(1, 1, 1);
  const warmMaterials = [
    new LineMaterial({ linewidth: 1 }),
    new LineMaterial({ linewidth: 1, dashed: true }),
    new MeshBasicMaterial(),
    new MeshBasicMaterial({ transparent: true, opacity: 0.5, depthWrite: false }),
  ] as const;
  const warmScene = new Scene();
  warmScene.add(
    new Line2(warmGeometry, warmMaterials[0]),
    new Line2(warmGeometry, warmMaterials[1]),
    new Mesh(warmSolid, warmMaterials[2]),
    new Mesh(warmSolid, warmMaterials[3])
  );
  renderer.compile(warmScene, camera);
  renderer.render(warmScene, camera);
  renderer.clear();

  let palette = options.palette;
  let reduced = options.reducedMotion;
  let visible = true;
  let disposed = false;
  let painted = false;
  let model: PlacedTopology | null = null;
  let graph: Graph | null = null;
  /** World units per CSS px on the hub plane. */
  let unit = 1;

  // Eased state. `flow` is how much work is moving (0 paused … 1 live); it scales both the
  // packets and the scene clock, so a pause decelerates everything to rest instead of cutting.
  let flow = 0;
  let flowTarget = 0;
  let pausedMix = 0;
  let clock = 0;
  const pointer = { x: 0, y: 0 };
  const look = { x: 0, y: 0 };
  const lastLook = { x: Number.NaN, y: Number.NaN };

  let frameId = 0;
  let lastTime = 0;
  const scratch = new Vector3();
  const flowColor = new Color();
  const pausedColor = new Color();

  function toWorld(x: number, y: number, depth: number, out: Vector3): Vector3 {
    if (!model) return out.set(0, 0, 0);
    const z = depth * DEPTH;
    const reach = (CAMERA_DISTANCE - z) / CAMERA_DISTANCE;
    return out.set(
      (x - model.width / 2) * unit * reach,
      -(y - model.height / 2) * unit * reach,
      z
    );
  }

  function toneColor(tone: FabricTone): string {
    if (tone === "ok") return palette.ok;
    if (tone === "warn") return palette.warn;
    if (tone === "err") return palette.err;
    return palette.idle;
  }

  function destroyGraph(): void {
    if (!graph) return;
    scene.remove(graph.root);
    for (const item of graph.disposables) item.dispose();
    graph = null;
  }

  function buildGraph(placed: PlacedTopology): Graph {
    const root = new Group();
    const disposables: { dispose(): void }[] = [];
    const spinners: Spinner[] = [];
    const tracks: Track[] = [];
    const anchors: Anchor[] = [];

    const lineMaterial = (color: string, width: number, dashed = false): LineMaterial => {
      // Edges are antialiased by the context's MSAA; alpha-to-coverage would stipple the
      // overlapping joins on tight branch corners.
      const material = new LineMaterial({ color, linewidth: width, dashed });
      if (dashed) {
        // In CSS px: dashed lines carry their own on-screen distances (see `polyline`)
        material.dashSize = 4;
        material.gapSize = 3.5;
      }
      disposables.push(material);
      return material;
    };

    /** Opaque faces hide the back edges; fat-line edges give a constant, crisp stroke. */
    const solid = (geometry: BufferGeometry, edge: string, face: Color, width: number): Group => {
      const group = new Group();
      const faces = new MeshBasicMaterial({
        color: face,
        polygonOffset: true,
        polygonOffsetFactor: 1,
        polygonOffsetUnits: 1,
      });
      const edges = new EdgesGeometry(geometry, 1);
      const strokes = new LineSegmentsGeometry().fromEdgesGeometry(edges);
      edges.dispose();
      group.add(new Mesh(geometry, faces), new LineSegments2(strokes, lineMaterial(edge, width)));
      disposables.push(geometry, faces, strokes);
      return group;
    };

    /**
     * `screenLengths` are cumulative CSS px along the polyline. Dashes are measured against them
     * rather than world distance, which a branch mostly spends travelling in depth.
     */
    const polyline = (points: Vector3[], material: LineMaterial, screenLengths?: number[]): Line2 => {
      const geometry = new LineGeometry().setPositions(points.flatMap((p) => [p.x, p.y, p.z]));
      if (screenLengths) {
        const spans = new Float32Array((points.length - 1) * 2);
        for (let i = 0; i < points.length - 1; i += 1) {
          spans[i * 2] = screenLengths[i];
          spans[i * 2 + 1] = screenLengths[i + 1];
        }
        const buffer = new InstancedInterleavedBuffer(spans, 2, 1);
        geometry.setAttribute("instanceDistanceStart", new InterleavedBufferAttribute(buffer, 1, 0));
        geometry.setAttribute("instanceDistanceEnd", new InterleavedBufferAttribute(buffer, 1, 1));
      }
      disposables.push(geometry);
      return new Line2(geometry, material);
    };

    const anchor = (node: PlacedNode): Vector3 => {
      const world = toWorld(node.x, node.y, node.depth, new Vector3());
      anchors.push({ id: node.id, x: node.x, y: node.y, world });
      return world;
    };

    // Hub: a slow icosahedron core inside a precessing orbit ring
    const hub = new Group();
    hub.position.copy(anchor(placed.hub));
    const core = solid(
      new IcosahedronGeometry(11 * unit, 0),
      palette.ink,
      mix(palette.surface, palette.ink, 0.07),
      1.4
    );
    core.rotation.set(0.42, 0.3, 0);
    spinners.push({ object: core, baseY: 0.3, speed: 0.32 });
    const ringPoints: Vector3[] = [];
    for (let i = 0; i <= 96; i += 1) {
      const a = (i / 96) * Math.PI * 2;
      ringPoints.push(new Vector3(Math.cos(a) * 17 * unit, Math.sin(a) * 17 * unit, 0));
    }
    const ringMaterial = lineMaterial(palette.flow, 1.5);
    const ring = polyline(ringPoints, ringMaterial);
    // Tilt, then roll about the view axis: the ring reads as a precessing orbit and never
    // turns edge-on (which would look like a strike through the hub).
    ring.rotation.order = "ZXY";
    hub.add(core, ring);
    root.add(hub);

    // Trunk + one branch per node
    const branches = [...placed.upstream, ...placed.runs];
    const hubWorld = toWorld(placed.hub.x, placed.trunkY, 0, new Vector3());
    const trunkEnd = Math.max(...branches.map((n) => branchJunctionX(n, placed.trunkY)));
    const wire = lineMaterial(palette.link, 1.25);
    const pending = lineMaterial(palette.link, 1.25, true);
    root.add(polyline([hubWorld, toWorld(trunkEnd, placed.trunkY, 0, new Vector3())], wire));

    const packetGeometry = new SphereGeometry(1, 14, 10);
    const packetCore = new MeshBasicMaterial({ color: palette.flow });
    const packetHalo = new MeshBasicMaterial({
      color: palette.flow,
      transparent: true,
      opacity: 0.2,
      depthWrite: false,
    });
    disposables.push(packetGeometry, packetCore, packetHalo);

    branches.forEach((node, index) => {
      const px = branchPoints(node, placed.trunkY);
      const world = px.map((p) => toWorld(p.x, p.y, node.depth * smooth(p.t), new Vector3()));
      const run = [0];
      for (let i = 1; i < px.length; i += 1) {
        run.push(run[i - 1] + Math.hypot(px[i].x - px[i - 1].x, px[i].y - px[i - 1].y));
      }
      root.add(node.linked ? polyline(world, wire) : polyline(world, pending, run));

      const tone = toneColor(node.tone);
      const face = mix(palette.surface, tone, 0.16);
      const glyph =
        node.kind === "service"
          ? solid(new OctahedronGeometry(6.5 * unit, 0), tone, face, 1.3)
          : solid(new BoxGeometry(10.5 * unit, 10.5 * unit, 10.5 * unit), tone, face, 1.3);
      const baseY = node.kind === "service" ? 0.4 : 0.72;
      glyph.rotation.set(node.kind === "service" ? 0.18 : 0.52, baseY, 0);
      glyph.position.copy(anchor(node));
      root.add(glyph);
      // Built from `active`, not `flowing`: a paused worker keeps its packets and spin so the
      // eased `flow` scalar can bring them to rest (and back) instead of popping them away.
      if (!node.active) return;
      spinners.push({ object: glyph, baseY, speed: node.kind === "service" ? 0.45 : 0.8 });
      // Packets ride hub → trunk → branch at a constant on-screen speed
      const points = [hubWorld, ...world];
      const lead = Math.abs(px[0].x - placed.hub.x);
      const lengths = [0, ...run.map((d) => lead + d)];
      const total = lengths[lengths.length - 1];
      const count = Math.max(node.kind === "run" ? 2 : 1, Math.round(total / 380));
      const packets: Object3D[] = [];
      for (let i = 0; i < count; i += 1) {
        const packet = new Group();
        const dot = new Mesh(packetGeometry, packetCore);
        dot.scale.setScalar(2.1 * unit);
        const halo = new Mesh(packetGeometry, packetHalo);
        halo.scale.setScalar(4.6 * unit);
        packet.add(dot, halo);
        packet.visible = false;
        packets.push(packet);
        root.add(packet);
      }
      tracks.push({ points, lengths, total, phase: (index * 0.37) % 1, packets });
    });

    return { root, spinners, tracks, anchors, ring, ringMaterial, disposables };
  }

  function rebuild(): void {
    destroyGraph();
    if (!model) return;
    flowColor.set(palette.flow);
    pausedColor.set(palette.warn);
    graph = buildGraph(model);
    scene.add(graph.root);
    lastLook.x = Number.NaN; // force label drift to be re-reported for the new anchors
  }

  function placePacket(track: Track, u: number, packet: Object3D): void {
    const distance = u * track.total;
    let i = 1;
    while (i < track.lengths.length - 1 && track.lengths[i] < distance) i += 1;
    const span = track.lengths[i] - track.lengths[i - 1] || 1;
    packet.position.lerpVectors(
      track.points[i - 1],
      track.points[i],
      (distance - track.lengths[i - 1]) / span
    );
    // Ease in out of the hub and into the node so packets never pop
    const strength = smooth(u / 0.08) * smooth((1 - u) / 0.1) * flow;
    packet.visible = strength > 0.02;
    packet.scale.setScalar(Math.max(strength, 0.001));
  }

  function update(dt: number): void {
    if (reduced) {
      flow = 0;
      pausedMix = atRest(model) ? 1 : 0;
      look.x = 0;
      look.y = 0;
    } else {
      flow = damp(flow, flowTarget, 4.5, dt);
      pausedMix = damp(pausedMix, atRest(model) ? 1 : 0, 6, dt);
      look.x = damp(look.x, pointer.x, 5, dt);
      look.y = damp(look.y, pointer.y, 5, dt);
    }
    clock += dt * flow;

    camera.position.set(look.x * PARALLAX_X, -look.y * PARALLAX_Y, CAMERA_DISTANCE);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();

    if (!graph || !model) return;
    for (const spinner of graph.spinners) {
      spinner.object.rotation.y = spinner.baseY + clock * spinner.speed;
    }
    graph.ring.rotation.set(1.08, 0, 0.314 + clock * 0.42);
    graph.ringMaterial.color.copy(flowColor).lerp(pausedColor, pausedMix);

    for (const track of graph.tracks) {
      const lap = (clock * PACKET_SPEED) / track.total + track.phase;
      track.packets.forEach((packet, i) => {
        const u = (lap + i / track.packets.length) % 1;
        placePacket(track, u, packet);
      });
    }

    if (onNodeDrift && (look.x !== lastLook.x || look.y !== lastLook.y)) {
      lastLook.x = look.x;
      lastLook.y = look.y;
      for (const item of graph.anchors) {
        scratch.copy(item.world).project(camera);
        onNodeDrift(
          item.id,
          (scratch.x * 0.5 + 0.5) * model.width - item.x,
          (0.5 - scratch.y * 0.5) * model.height - item.y
        );
      }
    }
  }

  function moving(): boolean {
    if (reduced || !visible || !model) return false;
    return (
      flow > SETTLE ||
      flow !== flowTarget ||
      look.x !== pointer.x ||
      look.y !== pointer.y ||
      pausedMix !== (atRest(model) ? 1 : 0)
    );
  }

  function frame(now: number): void {
    frameId = 0;
    if (disposed) return;
    const dt = lastTime ? Math.min(0.05, (now - lastTime) / 1000) : 1 / 60;
    lastTime = now;
    update(dt);
    renderer.render(scene, camera);
    if (!painted && model) {
      painted = true;
      onFirstFrame?.();
    }
    if (moving()) request();
    else lastTime = 0;
  }

  function request(): void {
    if (!frameId && !disposed) frameId = requestAnimationFrame(frame);
  }

  return {
    setModel(next) {
      const resized = !model || model.width !== next.width || model.height !== next.height;
      model = next;
      if (resized) {
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO));
        renderer.setSize(next.width, next.height, false);
        camera.aspect = next.width / next.height;
        camera.updateProjectionMatrix();
        unit = (2 * tanHalfFov * CAMERA_DISTANCE) / next.height;
      }
      // Nothing to animate unless the worker is live and at least one link carries work
      const carriesWork = [...next.upstream, ...next.runs].some((node) => node.active);
      flowTarget = !atRest(next) && carriesWork ? 1 : 0;
      rebuild();
      request();
    },
    setPalette(next) {
      palette = next;
      rebuild();
      request();
    },
    setReducedMotion(next) {
      reduced = next;
      request();
    },
    setVisible(next) {
      visible = next;
      if (next) request();
    },
    setPointer(x, y) {
      pointer.x = Math.min(1, Math.max(-1, x));
      pointer.y = Math.min(1, Math.max(-1, y));
      if (!reduced) request();
    },
    dispose() {
      disposed = true;
      if (frameId) cancelAnimationFrame(frameId);
      destroyGraph();
      warmGeometry.dispose();
      warmSolid.dispose();
      for (const material of warmMaterials) material.dispose();
      renderer.dispose();
      context.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
