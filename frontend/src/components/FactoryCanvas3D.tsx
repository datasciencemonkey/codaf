import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { REDUCED_MOTION_QUERY } from "../motion/gsapMotion";
import type { FabricPalette, FabricSceneHandle } from "./factoryScene";
import {
  FABRIC_DEFAULT_WIDTH,
  FABRIC_HEIGHT,
  FABRIC_MIN_WIDTH,
  FABRIC_UNFOLD_MARGIN,
  branchJunctionX,
  branchPoints,
  buildTopology,
  layoutTopology,
  runCapacity,
  type PlacedNode,
  type PlacedTopology,
  type TopologyRun,
} from "./factoryTopology";
import { ChevronIcon } from "./Icons";
import type { UgPhase } from "../terminal/readiness";

export interface FactoryCanvas3DProps {
  workerPaused: boolean;
  /** `false` when `/api/worker/status` reports a stale heartbeat; `null`/absent while unknown. */
  workerOnline?: boolean | null;
  authState: string;
  githubLogin: string | null;
  runs: readonly TopologyRun[];
  /** Browser Terminal readiness for the Unity Gateway node (#126); `null` while unknown. */
  terminalPhase?: UgPhase | null;
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
  /** Hold the scene on its last frame, e.g. while a modal scrim covers the workbench. */
  suspended?: boolean;
}

type Renderer = "svg" | "webgl";

/** Theme tokens the scene paints with, and the light-theme values used if one is unreadable. */
const PALETTE_TOKENS: Record<keyof FabricPalette, [token: string, fallback: string]> = {
  surface: ["--surface", "#ffffff"],
  ink: ["--ink", "#0f172a"],
  idle: ["--ink-muted", "#475569"],
  link: ["--fabric-wire", "#a3b1c4"],
  flow: ["--ok", "#0f766e"],
  ok: ["--ok", "#0f766e"],
  warn: ["--warn-border", "#d97706"],
  err: ["--err", "#b42318"],
};

const HEX_COLOR = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;

/** A lost WebGL context is rebuilt after this pause… */
const CONTEXT_RESTORE_DELAY_MS = 1500;
/** …unless it keeps dying: more than this many losses inside the window leaves the SVG in place. */
const MAX_CONTEXT_RESTORES = 2;
const CONTEXT_LOSS_WINDOW_MS = 30_000;

function readPalette(el: Element): FabricPalette {
  const styles = getComputedStyle(el);
  const palette = {} as FabricPalette;
  for (const key of Object.keys(PALETTE_TOKENS) as (keyof FabricPalette)[]) {
    const [token, fallback] = PALETTE_TOKENS[key];
    const value = styles.getPropertyValue(token).trim();
    palette[key] = HEX_COLOR.test(value) ? value : fallback;
  }
  return palette;
}

/** Real browsers with WebGL2 only — jsdom has neither, so it never touches a canvas context. */
function canRenderWebGL(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    typeof WebGL2RenderingContext !== "undefined"
  );
}

function wirePath(node: PlacedNode, trunkY: number): string {
  return branchPoints(node, trunkY)
    .map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
    .join(" ");
}

/** Static, theme-token-driven rendering of the same layout the WebGL scene animates. */
function FabricSvg({ placed }: { placed: PlacedTopology }) {
  const branches = [...placed.upstream, ...placed.runs];
  const trunkEnd = Math.max(...branches.map((n) => branchJunctionX(n, placed.trunkY)));
  return (
    <svg
      className="codaf-fabric-svg"
      viewBox={`0 0 ${placed.width} ${placed.height}`}
      width={placed.width}
      height={placed.height}
      aria-hidden="true"
      focusable="false"
    >
      <path
        className="codaf-fabric-wire"
        d={`M${placed.hub.x} ${placed.trunkY} H${trunkEnd.toFixed(1)}`}
      />
      {branches.map((node) => (
        <path
          key={`wire-${node.id}`}
          className={node.linked ? "codaf-fabric-wire" : "codaf-fabric-wire is-pending"}
          d={wirePath(node, placed.trunkY)}
        />
      ))}
      <g className="codaf-fabric-glyph is-hub" transform={`translate(${placed.hub.x} ${placed.hub.y})`}>
        <ellipse className="codaf-fabric-ring" rx="17" ry="8" transform="rotate(-18)" />
        <path d="M0 -11 L9.5 -5.5 V5.5 L0 11 L-9.5 5.5 V-5.5 Z" />
      </g>
      {branches.map((node) => (
        <g
          key={`glyph-${node.id}`}
          className={`codaf-fabric-glyph is-${node.tone}`}
          transform={`translate(${node.x} ${node.y})`}
        >
          {node.kind === "service" ? (
            <path d="M0 -7 L6.5 0 L0 7 L-6.5 0 Z" />
          ) : (
            <rect x="-5.5" y="-5.5" width="11" height="11" rx="1.5" />
          )}
        </g>
      ))}
    </svg>
  );
}

/**
 * Factory Topology strip: the Control Plane hub fanning out to Genie One, Unity Gateway, GitHub
 * and every run in flight.
 *
 * Labels are real HTML (crisp, selectable, read by assistive tech). Underneath them sits an SVG
 * drawing of the map; where WebGL2 is available a lazy-loaded Three.js scene takes over that
 * layer and adds depth, parallax and live flow. The scene freezes when the worker is paused or
 * offline, under `prefers-reduced-motion`, and whenever the strip is off screen.
 */
export function FactoryCanvas3D({
  workerPaused,
  workerOnline = null,
  authState,
  githubLogin,
  runs,
  terminalPhase,
  collapsed = false,
  onToggleCollapsed,
  suspended = false,
}: FactoryCanvas3DProps) {
  const rootRef = useRef<HTMLElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const hostRef = useRef<HTMLDivElement | null>(null);
  const sceneRef = useRef<FabricSceneHandle | null>(null);
  const labelRefs = useRef(new Map<string, HTMLElement>());
  const onScreenRef = useRef(true);
  const contextLoss = useRef({ count: 0, at: 0 });
  const stageId = useId();
  const [width, setWidth] = useState(0);
  const [compact, setCompact] = useState(false);
  const [renderer, setRenderer] = useState<Renderer>("svg");
  const [sceneEpoch, setSceneEpoch] = useState(0);

  // Track the strip's inner width; it drives both the layout and the WebGL drawing buffer
  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!root || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const next = Math.round(root.clientWidth);
      setWidth(next);
      setCompact(
        (folded) =>
          next > 0 && next < (folded ? FABRIC_MIN_WIDTH + FABRIC_UNFOLD_MARGIN : FABRIC_MIN_WIDTH)
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    return () => observer.disconnect();
  }, []);

  const expanded = !collapsed && !compact;
  const stageWidth = width || FABRIC_DEFAULT_WIDTH;
  const runsKey = runs.map((r) => `${r.run_id}\u0000${r.target}\u0000${r.state}`).join("\u0001");

  const topology = useMemo(
    () =>
      buildTopology({
        workerPaused,
        workerOnline,
        authState,
        githubLogin,
        runs,
        terminalPhase,
        maxRuns: runCapacity(stageWidth),
      }),
    // `runsKey` stands in for `runs`, whose array identity changes on every live refresh
    [workerPaused, workerOnline, authState, githubLogin, runsKey, terminalPhase, stageWidth]
  );
  const placed = useMemo(
    () => layoutTopology(topology, stageWidth, FABRIC_HEIGHT),
    [topology, stageWidth]
  );
  // Latest values for callbacks that outlive a render (the async scene import, observers)
  const placedRef = useRef(placed);
  const suspendedRef = useRef(suspended);
  useLayoutEffect(() => {
    placedRef.current = placed;
    suspendedRef.current = suspended;
  });

  const handleDrift = useCallback((id: string, dx: number, dy: number) => {
    const label = labelRefs.current.get(id);
    if (label) label.style.transform = `translate3d(${dx.toFixed(2)}px, ${dy.toFixed(2)}px, 0)`;
  }, []);

  // Mount the WebGL scene (lazy chunk) for as long as the stage is on the page
  useEffect(() => {
    const host = hostRef.current;
    const stage = stageRef.current;
    if (!expanded || !host || !stage || !canRenderWebGL()) return;

    const canvas = document.createElement("canvas");
    const context = canvas.getContext("webgl2", {
      antialias: true,
      alpha: true,
      powerPreference: "low-power",
    });
    if (!context) return; // WebGL2 unavailable: the SVG layer is the visual

    let cancelled = false;
    let scene: FabricSceneHandle | null = null;
    let restoreTimer = 0;
    const motionQuery = window.matchMedia(REDUCED_MOTION_QUERY);
    const labels = labelRefs.current;

    const release = () => {
      scene?.dispose();
      scene = null;
      sceneRef.current = null;
      for (const label of labels.values()) label.style.transform = "";
    };
    // GPU reset, driver update, context eviction: drop to the SVG at once, then rebuild the scene
    // on a fresh canvas. A context that keeps dying is left alone until the strip remounts.
    const onContextLost = () => {
      canvas.removeEventListener("webglcontextlost", onContextLost);
      release();
      canvas.remove();
      setRenderer("svg");
      const loss = contextLoss.current;
      const now = Date.now();
      loss.count = now - loss.at < CONTEXT_LOSS_WINDOW_MS ? loss.count + 1 : 1;
      loss.at = now;
      if (loss.count <= MAX_CONTEXT_RESTORES) {
        restoreTimer = window.setTimeout(
          () => setSceneEpoch((epoch) => epoch + 1),
          CONTEXT_RESTORE_DELAY_MS
        );
      }
    };
    const onMotionChange = () => scene?.setReducedMotion(motionQuery.matches);
    const themeObserver = new MutationObserver(() => scene?.setPalette(readPalette(stage)));
    const visibility =
      typeof IntersectionObserver === "undefined"
        ? null
        : new IntersectionObserver((entries) => {
            // A batch can hold several transitions for the stage; only the newest is current
            onScreenRef.current = entries[entries.length - 1].isIntersecting;
            scene?.setVisible(onScreenRef.current && !suspendedRef.current);
          });

    canvas.addEventListener("webglcontextlost", onContextLost);
    host.appendChild(canvas);

    void import("./factoryScene")
      .then(({ createFabricScene }) => {
        if (cancelled) return;
        scene = createFabricScene({
          canvas,
          context,
          palette: readPalette(stage),
          reducedMotion: motionQuery.matches,
          onNodeDrift: handleDrift,
          onFirstFrame: () => {
            if (!cancelled) setRenderer("webgl");
          },
        });
        sceneRef.current = scene;
        scene.setVisible(!suspendedRef.current);
        scene.setModel(placedRef.current);
        motionQuery.addEventListener("change", onMotionChange);
        themeObserver.observe(document.documentElement, {
          attributes: true,
          attributeFilter: ["data-theme"],
        });
        visibility?.observe(stage);
      })
      .catch(() => {
        // The scene chunk failed to load or initialise: keep the SVG layer
        release();
      });

    return () => {
      cancelled = true;
      window.clearTimeout(restoreTimer);
      motionQuery.removeEventListener("change", onMotionChange);
      themeObserver.disconnect();
      visibility?.disconnect();
      canvas.removeEventListener("webglcontextlost", onContextLost);
      if (scene) release();
      else context.getExtension("WEBGL_lose_context")?.loseContext();
      canvas.remove();
      setRenderer("svg");
    };
  }, [expanded, handleDrift, sceneEpoch]);

  useEffect(() => {
    sceneRef.current?.setModel(placed);
  }, [placed]);

  useEffect(() => {
    sceneRef.current?.setVisible(onScreenRef.current && !suspended);
  }, [suspended]);

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.pointerType !== "mouse" || !sceneRef.current) return;
    const rect = event.currentTarget.getBoundingClientRect();
    sceneRef.current.setPointer(
      ((event.clientX - rect.left) / rect.width) * 2 - 1,
      ((event.clientY - rect.top) / rect.height) * 2 - 1
    );
  };

  const nodes = [placed.hub, ...placed.upstream, ...placed.runs];

  return (
    <section
      ref={rootRef}
      className={expanded ? "codaf-fabric" : "codaf-fabric is-collapsed"}
      aria-label="Factory topology"
      data-testid="factory-topology"
      data-renderer={expanded ? renderer : "none"}
      // Whether work is moving: an offline worker rests the strip (and warns its ring) like a pause
      data-flow={topology.paused || topology.offline ? "paused" : "live"}
    >
      {expanded ? (
        <div
          id={stageId}
          ref={stageRef}
          className="codaf-fabric-stage"
          style={{ height: FABRIC_HEIGHT }}
          onPointerMove={handlePointerMove}
          onPointerLeave={() => sceneRef.current?.setPointer(0, 0)}
        >
          <FabricSvg placed={placed} />
          <div ref={hostRef} className="codaf-fabric-canvas" aria-hidden="true" />
          <ul className="codaf-fabric-labels" aria-label="Topology nodes">
            {nodes.map((node) => (
              <li
                key={node.id}
                className={`codaf-fabric-label is-${node.kind} is-${node.tone} is-${node.labelSide}`}
                style={{ left: node.labelX, top: node.labelY, maxWidth: node.labelWidth }}
                data-testid={`fabric-node-${node.id}`}
              >
                <span
                  className="codaf-fabric-label-text"
                  ref={(el) => {
                    if (el) labelRefs.current.set(node.id, el);
                    else labelRefs.current.delete(node.id);
                  }}
                >
                  <span className="codaf-fabric-label-name">{node.label}</span>
                  <span className="codaf-fabric-label-detail">{node.detail}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="codaf-fabric-summary" data-testid="factory-topology-summary">
          <strong>Factory topology</strong>
          <span>{topology.summary}</span>
        </p>
      )}
      {onToggleCollapsed && !compact && (
        <button
          type="button"
          className="btn-ghost btn-icon codaf-fabric-toggle"
          aria-expanded={expanded}
          aria-controls={expanded ? stageId : undefined}
          aria-label={expanded ? "Hide factory topology" : "Show factory topology"}
          data-testid="factory-topology-toggle"
          onClick={onToggleCollapsed}
        >
          <ChevronIcon size={14} direction={expanded ? "up" : "down"} />
        </button>
      )}
    </section>
  );
}
