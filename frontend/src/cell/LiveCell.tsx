import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type PointerEvent } from "react";
import { flushSync } from "react-dom";
import { CellGlyph } from "../floor/CellGlyph";
import { REDUCED_MOTION_QUERY } from "../motion/gsapMotion";
import { CORE, VIEW, layoutCell, lineLength } from "./cellGeometry";
import type { CellPalette, CellSceneHandle } from "./cellScene";
import { runToCellModel, type CellRun } from "./runToCellModel";
import "../floor/cell.styles.css";

/** The focused bay's Cell is this big (S1's described Cell). */
const SIZE = 200;
/** On a phone the Cell is the SVG picture (spec §4.3); the Floor's phone breakpoint. */
const PHONE_QUERY = "(max-width: 640px)";
/** High-contrast modes recolour the SVG; the canvas would keep the brand palette. */
const FORCED_COLORS_QUERY = "(forced-colors: active)";
/** The glint's length along the line, in view units (the WebGL scene's too). */
const GLINT = 7;
/** At most one pulse per this long; a burst inside it ends in one more pulse (spec §4.3). */
const PULSE_GAP_MS = 500;
/** A lost WebGL context is rebuilt after this pause… */
const CONTEXT_RESTORE_DELAY_MS = 1500;
/** …unless it keeps dying: more than this many losses inside any 30 s leaves the SVG. */
const MAX_CONTEXT_RESTORES = 2;
const CONTEXT_LOSS_WINDOW_MS = 30_000;

/** The Floor tokens the scene paints with, and the light-theme value if one is unreadable. */
const PALETTE_TOKENS: Record<keyof CellPalette, [token: string, fallback: string]> = {
  ground: ["--canvas", "#f9f7f4"],
  ring: ["--rule-strong", "#bcc6ca"],
  band: ["--rule", "rgba(107, 128, 136, 0.34)"],
  started: ["--ink-secondary", "#303f47"],
  tick: ["--ink-muted", "#536870"],
  ink: ["--ink", "#0b2026"],
  claude: ["--agent-claude", "#00875c"],
  codex: ["--agent-codex", "#2272b4"],
  stop: ["--stop", "#a86b00"],
  hit: ["--hit", "#0b2026"],
};

const HEX = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i;
const RGB = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:[\s,/]+([\d.]+%?))?\s*\)$/i;

/** A token as an [r, g, b, alpha] tuple, or null if it is not a plain hex or rgb() colour. */
function channels(value: string): [number, number, number, number] | null {
  const hex = HEX.exec(value);
  if (hex) {
    const h = hex[1].length === 3 ? [...hex[1]].map((c) => c + c).join("") : hex[1];
    return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)).concat(1) as [number, number, number, number];
  }
  const rgb = RGB.exec(value);
  if (!rgb) return null;
  const alpha = rgb[4] === undefined ? 1 : rgb[4].endsWith("%") ? parseFloat(rgb[4]) / 100 : parseFloat(rgb[4]);
  return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3]), alpha];
}

const toHex = (c: number[]) => `#${c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;

/** Every token as a solid hex colour; a translucent one (--rule) is mixed over the ground. */
function readPalette(el: Element): CellPalette {
  const styles = getComputedStyle(el);
  const read = (key: keyof CellPalette) => {
    const [token, fallback] = PALETTE_TOKENS[key];
    return channels(styles.getPropertyValue(token).trim()) ?? channels(fallback)!;
  };
  const ground = read("ground");
  const palette = {} as CellPalette;
  for (const key of Object.keys(PALETTE_TOKENS) as (keyof CellPalette)[]) {
    const [r, g, b, a] = read(key);
    palette[key] = toHex([r, g, b].map((v, i) => ground[i] + (v - ground[i]) * a));
  }
  return palette;
}

/** Real browsers with WebGL2 only: jsdom has neither, so it never touches a canvas context. */
const canRenderWebGL = () =>
  typeof window !== "undefined" && typeof window.matchMedia === "function" && typeof WebGL2RenderingContext !== "undefined";

function useMedia(query: string): boolean {
  // Stable per query, so a re-render (the bay's clock ticks every second) never resubscribes
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (typeof window.matchMedia !== "function") return () => undefined;
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    [query],
  );
  return useSyncExternalStore(
    subscribe,
    () => typeof window.matchMedia === "function" && window.matchMedia(query).matches,
    () => false,
  );
}

/**
 * One pulse per rise of the live count after the Cell opened (never for the count it opened
 * with): the first at once, then at most one per 500 ms, a burst ending in one more. The count
 * can fall (a poll moves `last_event_at` past streamed lines it does not count); the mark falls
 * with it, so the next real event still pulses.
 */
function usePulse(count: number): number {
  const seen = useRef(count);
  const last = useRef(-Infinity);
  const timer = useRef<number | null>(null);
  const [pulse, setPulse] = useState(0);
  useEffect(() => {
    if (count <= seen.current) {
      seen.current = count;
      return;
    }
    seen.current = count;
    if (timer.current !== null) return;
    const fire = () => {
      timer.current = null;
      last.current = Date.now();
      setPulse((n) => n + 1);
    };
    const wait = last.current + PULSE_GAP_MS - Date.now();
    if (wait <= 0) fire();
    else timer.current = window.setTimeout(fire, wait);
  }, [count]);
  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    },
    [],
  );
  return pulse;
}

/** The app's one WebGL context (spec §4.3): the live Cell that holds it, and how it lets go. */
let holder: { release: () => void } | null = null;

/**
 * The focused bay's Cell, live (Floorplan spec §4.3, #227): the run's Sandbox as a three.js
 * barrel that moves only with real run events. Its picture is S1's `CellGlyph`, drawn in depth.
 *
 * The S1 SVG is always mounted: it paints first, it is what every fallback shows (reduced
 * motion, a phone, no WebGL2, a lost context), and it is the accessible picture (`role="img"`,
 * named from `runToCellModel`) in both modes. Two frames after first paint the three.js chunk
 * loads (never with the entry), on a WebGL2 context this component makes itself; once the scene
 * has drawn, `data-renderer` flips to `webgl` and the SVG gives way. One context for the whole
 * app: a second live Cell takes it from the first, which drops back to its SVG. The scene draws
 * nothing at rest, pauses off-screen and in a hidden tab, and is disposed (its context lost on
 * purpose) as soon as the bay closes.
 *
 * `eventCount` is the live count (the poll's plus the stream's newer events): each rise is a
 * real event and pulses the Cell, at most once per 500 ms.
 */
export function LiveCell({ run, eventCount }: { run: CellRun; eventCount: number }) {
  const live = useMemo(() => ({ ...run, event_count: eventCount }), [run, eventCount]);
  const model = useMemo(() => runToCellModel(live), [live]);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const sceneRef = useRef<CellSceneHandle | null>(null);
  const modelRef = useRef(model);
  const contextLosses = useRef<number[]>([]);
  const [renderer, setRenderer] = useState<"svg" | "webgl">("svg");
  const [sceneEpoch, setSceneEpoch] = useState(0);
  const reducedMotion = useMedia(REDUCED_MOTION_QUERY);
  const phone = useMedia(PHONE_QUERY);
  const forcedColors = useMedia(FORCED_COLORS_QUERY);
  const pulse = usePulse(eventCount);
  // The pulse the SVG may play: only one that arrived while it was the picture, so falling back
  // from WebGL never replays an event the scene already showed
  const [svgPulse, setSvgPulse] = useState(0);

  useLayoutEffect(() => {
    modelRef.current = model;
    sceneRef.current?.setModel(model);
  }, [model]);

  useEffect(() => {
    if (pulse === 0) return;
    if (sceneRef.current) sceneRef.current.pulse();
    else setSvgPulse(pulse);
  }, [pulse]);

  useEffect(() => {
    const box = boxRef.current;
    const svg = box?.querySelector<SVGSVGElement>("svg.fp-cell");
    if (!box || !svg || reducedMotion || phone || forcedColors || !canRenderWebGL()) return;

    let teardown: (() => void) | null = null;
    const mount = (): (() => void) | null => {
      // The app's one context: whoever holds it lets go before this one is made
      holder?.release();
      const canvas = document.createElement("canvas");
      canvas.className = "fp-cell-gl";
      canvas.setAttribute("aria-hidden", "true");
      const context = canvas.getContext("webgl2", { antialias: true, alpha: true, powerPreference: "low-power" });
      if (!context) return null; // No WebGL2: the SVG is the picture

      let cancelled = false;
      let scene: CellSceneHandle | null = null;
      let restoreTimer = 0;
      let onScreen = true;

      const release = () => {
        scene?.dispose();
        scene = null;
        sceneRef.current = null;
        delete box.dataset.pulse;
      };
      // GPU reset, driver update, eviction: the SVG at once, then a rebuild on a fresh canvas
      const onContextLost = () => {
        canvas.removeEventListener("webglcontextlost", onContextLost);
        release();
        canvas.remove();
        flushSync(() => setRenderer("svg"));
        const now = Date.now();
        const losses = contextLosses.current.filter((at) => now - at < CONTEXT_LOSS_WINDOW_MS);
        losses.push(now);
        contextLosses.current = losses;
        if (losses.length <= MAX_CONTEXT_RESTORES) {
          restoreTimer = window.setTimeout(() => setSceneEpoch((n) => n + 1), CONTEXT_RESTORE_DELAY_MS);
        }
      };
      const updateVisible = () => scene?.setVisible(onScreen && !document.hidden);
      const visibility =
        typeof IntersectionObserver === "undefined"
          ? null
          : new IntersectionObserver((entries) => {
              // A batch can hold several transitions; only the newest is current
              onScreen = entries[entries.length - 1].isIntersecting;
              updateVisible();
            });
      const resize = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => scene?.setSize(box.clientWidth, box.clientHeight));
      const themeObserver = new MutationObserver(() => scene?.setPalette(readPalette(box)));
      // Zoom, or a move to another screen, changes the pixel ratio without resizing the box
      let ratio: MediaQueryList | null = null;
      const onRatio = () => {
        scene?.setSize(box.clientWidth, box.clientHeight);
        watchRatio();
      };
      const watchRatio = () => {
        ratio?.removeEventListener("change", onRatio);
        ratio = window.matchMedia(`(resolution: ${window.devicePixelRatio}dppx)`);
        ratio.addEventListener("change", onRatio);
      };

      canvas.addEventListener("webglcontextlost", onContextLost);
      box.insertBefore(canvas, svg);

      void import("./cellScene")
        .then(({ createCellScene }) => {
          if (cancelled) return;
          scene = createCellScene({
            canvas,
            context,
            palette: readPalette(box),
            model: modelRef.current,
            size: [box.clientWidth, box.clientHeight],
            // The focus dolly plays once, for a live run, on the bay's first scene
            dolly: !modelRef.current.finished && sceneEpoch === 0,
            // Synchronous, so the canvas's first frame and the SVG giving way land in one paint
            onFirstFrame: () => {
              if (cancelled) return;
              flushSync(() => {
                setRenderer("webgl");
                setSvgPulse(0);
              });
            },
            onPulse: (playing) => {
              if (playing) box.dataset.pulse = "playing";
              else delete box.dataset.pulse;
            },
          });
          sceneRef.current = scene;
          themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
          document.addEventListener("visibilitychange", updateVisible);
          visibility?.observe(box);
          resize?.observe(box);
          watchRatio();
        })
        .catch(() => {
          // The chunk failed to load or initialise: keep the SVG and free the context. Not a
          // loss to recover from, so the listener goes first (a rebuild would only fail again)
          canvas.removeEventListener("webglcontextlost", onContextLost);
          release();
          context.getExtension("WEBGL_lose_context")?.loseContext();
          canvas.remove();
        });

      let stopped = false;
      const stop = () => {
        if (stopped) return;
        stopped = true;
        cancelled = true;
        window.clearTimeout(restoreTimer);
        themeObserver.disconnect();
        visibility?.disconnect();
        resize?.disconnect();
        ratio?.removeEventListener("change", onRatio);
        document.removeEventListener("visibilitychange", updateVisible);
        canvas.removeEventListener("webglcontextlost", onContextLost);
        if (scene) release();
        else context.getExtension("WEBGL_lose_context")?.loseContext();
        canvas.remove();
        if (holder === lease) holder = null;
      };
      const lease = {
        release: () => {
          stop();
          setRenderer("svg");
        },
      };
      holder = lease;
      return stop;
    };
    // Nothing WebGL before the first paint: the SVG paints, then the context and the chunk
    let paint = requestAnimationFrame(() => {
      paint = requestAnimationFrame(() => {
        paint = 0;
        teardown = mount();
      });
    });
    return () => {
      cancelAnimationFrame(paint);
      teardown?.();
      setRenderer("svg");
    };
  }, [reducedMotion, phone, forcedColors, sceneEpoch]);

  // The camera follows a mouse a few degrees on a live run; touch and finished runs keep still
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (event.pointerType !== "mouse" || model.finished) return;
    const el = event.currentTarget;
    const rect = el.getBoundingClientRect();
    sceneRef.current?.setPointer(((event.clientX - rect.left) / el.clientWidth) * 2 - 1, ((event.clientY - rect.top) / el.clientHeight) * 2 - 1);
  };

  const path = renderer === "svg" && svgPulse > 0 && svgPulse === pulse && !reducedMotion ? layoutCell(model).path : null;
  // The glint runs from the core's edge to the head: one dash, slid along in user units
  const start = lineLength(model.rho, CORE);
  const dash = path ? Math.max(0.5, Math.min(GLINT, path.length - start)) : 0;
  const px = VIEW / SIZE;
  return (
    <div
      ref={boxRef}
      className="fp-cell-live"
      data-renderer={renderer}
      onPointerMove={onPointerMove}
      onPointerLeave={() => sceneRef.current?.setPointer(0, 0)}
    >
      <CellGlyph run={live} size={SIZE} described />
      {path && (
        // The SVG's own pulse (a phone, or no WebGL): a glint runs the line once, then the head
        // pings. Keyed per pulse, so each real event plays it once.
        <svg className="fp-cell-pulse-layer" viewBox={`-50 -50 ${VIEW} ${VIEW}`} aria-hidden="true" focusable="false" data-agent={model.agent}>
          <path
            key={`g${pulse}`}
            className="fp-cell-pulse"
            d={path.d}
            strokeWidth={2.5 * px}
            strokeDasharray={`${dash.toFixed(2)} ${VIEW * 4}`}
            style={{ ["--cell-glint-from" as string]: `${(dash - start).toFixed(2)}px`, ["--cell-glint-to" as string]: `${(dash - path.length).toFixed(2)}px` }}
          />
          {/* The Sandbox covers the glint's start, as the Cell's own core covers its line */}
          <circle className="fp-cell-core" data-started r={CORE} strokeWidth={px} />
          <circle key={`p${pulse}`} className="fp-cell-ping" cx={path.end[0].toFixed(2)} cy={path.end[1].toFixed(2)} r={2 * px} strokeWidth={1.5 * px} />
        </svg>
      )}
    </div>
  );
}
