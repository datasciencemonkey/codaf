import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { flushSync } from "react-dom";
import { REDUCED_MOTION_QUERY } from "../../motion/gsapMotion";
import { EventDisplaySvg } from "./EventDisplaySvg";
import type {
  EventPalette,
  EventSceneHandle,
  LabelOffsets,
  MarkDraw,
  MarkOpacity,
} from "./eventScene";
import type { Point } from "./geometry";
import type { EventModel, Track } from "./model";

type Renderer = "svg" | "webgl";

/** Tokens the scene paints with, and the light-theme value used if one is unreadable. */
const PALETTE_TOKENS: Record<keyof EventPalette, [token: string, fallback: string]> = {
  ground: ["--pf-ground", "#F9F7F4"],
  fill: ["--pf-fill", "#EEEDE9"],
  ring: ["--pf-ring", "#BCC6CA"],
  ringStrong: ["--pf-ring-strong", "#6B8088"],
  claude: ["--pf-claude", "#00875C"],
  codex: ["--pf-codex", "#2272B4"],
  deposit: ["--pf-deposit", "#A86B00"],
  hit: ["--pf-hit", "#0B2026"],
};

const HEX_COLOR = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;

/** A lost WebGL context is rebuilt after this pause… */
const CONTEXT_RESTORE_DELAY_MS = 1500;
/** …unless it keeps dying: more than this many losses inside any 30 s leaves the SVG. */
const MAX_CONTEXT_RESTORES = 2;
const CONTEXT_LOSS_WINDOW_MS = 30_000;
/** A press becomes a drag once the pointer has moved this far (CSS px). */
const DRAG_THRESHOLD = 4;

function readPalette(el: Element): EventPalette {
  const styles = getComputedStyle(el);
  const palette = {} as EventPalette;
  for (const key of Object.keys(PALETTE_TOKENS) as (keyof EventPalette)[]) {
    const [token, fallback] = PALETTE_TOKENS[key];
    const value = styles.getPropertyValue(token).trim();
    palette[key] = HEX_COLOR.test(value) ? value : fallback;
  }
  return palette;
}

/** Real browsers with WebGL2 only: jsdom has neither, so it never touches a canvas context. */
function canRenderWebGL(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    typeof WebGL2RenderingContext !== "undefined"
  );
}

function subscribeReducedMotion(onChange: () => void): () => void {
  if (typeof window.matchMedia !== "function") return () => undefined;
  const query = window.matchMedia(REDUCED_MOTION_QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

const readReducedMotion = () =>
  typeof window.matchMedia === "function" && window.matchMedia(REDUCED_MOTION_QUERY).matches;

/** The DOM labels the scene moves with its anchors, in the order `LabelOffsets` lists them. */
const LABEL_SELECTORS: [keyof LabelOffsets, string][] = [
  ["rings", ".pf-det-ringno"],
  ["tracks", ".pf-det-label"],
  ["keys", ".pf-det-key"],
];

function placeLabels(svg: SVGSVGElement, offsets: LabelOffsets | null): void {
  for (const [key, selector] of LABEL_SELECTORS) {
    svg.querySelectorAll<SVGElement>(selector).forEach((el, i) => {
      const p: Point | undefined = offsets?.[key][i];
      // CSS px on an SVG element are viewBox units
      el.style.transform = p ? `translate(${p[0].toFixed(2)}px, ${p[1].toFixed(2)}px)` : "";
    });
  }
}

const opacityOf = (el: Element | null): number => {
  const value = el ? parseFloat(getComputedStyle(el).opacity) : 1;
  return Number.isFinite(value) ? value : 1;
};

/**
 * Each run's or stop's opacity as the SVG draws it, however it was dimmed. Home's isolation
 * (`data-dim`, home.css) fades a group's children and can keep a run's result block lit, so the
 * line and the block are read separately, each times the group's own opacity. In WebGL mode the
 * marks are painted transparent rather than hidden with opacity, so these values stay readable.
 */
function readMarkOpacity(svg: SVGSVGElement): Record<string, MarkOpacity> {
  const out: Record<string, MarkOpacity> = {};
  svg.querySelectorAll<SVGGElement>("[data-mark]").forEach((g) => {
    const group = opacityOf(g);
    const line = group * opacityOf(g.querySelector(".pf-det-run, .pf-det-flag-run"));
    // A landed result, a stop's bars, a stopped run's halt block or a judge flag's outlines
    const block = g.querySelector(".pf-det-hit, .pf-det-dep, .pf-det-halt, .pf-det-flag");
    out[g.dataset.mark!] = { line, block: block ? group * opacityOf(block) : line };
  });
  return out;
}

const fraction = (value: string | undefined): number => {
  const n = parseFloat(value ?? "");
  return Number.isFinite(n) ? n : 1;
};

/**
 * How far each mark is drawn on, while Home's collision plays (home/motion.ts writes `data-draw`
 * and `data-land` on the group). A mark without them is drawn in full.
 */
function readMarkDraw(svg: SVGSVGElement): Record<string, MarkDraw> {
  const out: Record<string, MarkDraw> = {};
  svg.querySelectorAll<SVGGElement>("[data-mark][data-draw]").forEach((g) => {
    out[g.dataset.mark!] = { line: fraction(g.dataset.draw), block: fraction(g.dataset.land) };
  });
  return out;
}

/** Each quadrant highlight's opacity as drawn, mid cross-fade included (home.css). */
function readSectorOpacity(svg: SVGSVGElement): Partial<Record<Track, number>> {
  const out: Partial<Record<Track, number>> = {};
  svg.querySelectorAll<SVGPathElement>(".pf-det-quad[data-track]").forEach((quad) => {
    out[quad.dataset.track as Track] = opacityOf(quad);
  });
  return out;
}

/**
 * Whether a mark's or a quadrant's opacity is mid-animation (a ring pulse elsewhere in the SVG
 * does not count).
 */
function marksAnimating(svg: SVGSVGElement): boolean {
  return (svg.getAnimations?.({ subtree: true }) ?? []).some((animation) => {
    const target = (animation.effect as KeyframeEffect | null)?.target;
    return Boolean(target?.closest("[data-mark], .pf-det-quad"));
  });
}

/** Everything the scene mirrors from the SVG: isolation, the draw-on and the quadrant fade. */
function mirror(scene: EventSceneHandle | null, svg: SVGSVGElement): void {
  scene?.setMarkOpacity(readMarkOpacity(svg));
  scene?.setMarkDraw(readMarkDraw(svg));
  scene?.setSectorOpacity(readSectorOpacity(svg));
}

export interface EventDisplayProps {
  model: EventModel;
  className?: string;
}

/**
 * The event display (design spec §8.3): the SVG detector, upgraded to a lazy three.js scene in
 * the same box where WebGL2 is available and motion is allowed. A drop-in for `EventDisplaySvg`.
 *
 * The SVG is always mounted. It is what paints first, what every fallback returns to, and the
 * accessible picture (`role="img"` and its `aria-label`) in both modes. Once the scene has drawn
 * its first frame, `data-renderer` flips to `webgl`: the canvas shows the rings, bands and marks,
 * and the SVG keeps only its labels (moved with the scene's projection) and its hit targets.
 * `className` goes on the box (`EventDisplaySvg` puts it on the svg), which fills its parent
 * exactly as the SVG does; descendant selectors such as `.x .pf-det-run` keep working.
 */
export function EventDisplay({ model, className }: EventDisplayProps) {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const sceneRef = useRef<EventSceneHandle | null>(null);
  const modelRef = useRef(model);
  const contextLosses = useRef<number[]>([]);
  const dragRef = useRef<{ x: number; y: number; id: number; active: boolean } | null>(null);
  const [renderer, setRenderer] = useState<Renderer>("svg");
  const [sceneEpoch, setSceneEpoch] = useState(0);
  const reducedMotion = useSyncExternalStore(
    subscribeReducedMotion,
    readReducedMotion,
    () => false,
  );

  useLayoutEffect(() => {
    modelRef.current = model;
    sceneRef.current?.setModel(model);
  }, [model]);

  // Mount the WebGL scene (lazy chunk) for as long as the box is on the page
  useEffect(() => {
    const box = boxRef.current;
    const svg = box?.querySelector<SVGSVGElement>("svg.pf-det");
    if (!box || !svg || reducedMotion || !canRenderWebGL()) return;

    // Nothing WebGL happens before the first paint: the SVG paints, then (two frames later) the
    // context is created and the scene chunk requested, so neither competes with the page's LCP
    let teardown: (() => void) | null = null;
    const mount = (): (() => void) | null => {
      const canvas = document.createElement("canvas");
      canvas.className = "pf-det-gl";
      canvas.setAttribute("aria-hidden", "true");
      const context = canvas.getContext("webgl2", {
        antialias: true,
        alpha: true,
        powerPreference: "low-power",
      });
      if (!context) return null; // WebGL2 unavailable: the SVG is the picture

      let cancelled = false;
      let scene: EventSceneHandle | null = null;
      let restoreTimer = 0;
      let markFrame = 0;
      let onScreen = true;

      const release = () => {
        scene?.dispose();
        scene = null;
        sceneRef.current = null;
        placeLabels(svg, null);
      };
      // GPU reset, driver update, context eviction: drop to the SVG at once, then rebuild on a fresh
      // canvas. A context that keeps dying is left alone until the display remounts.
      const onContextLost = () => {
        canvas.removeEventListener("webglcontextlost", onContextLost);
        release();
        canvas.remove();
        // Synchronous, so the SVG's marks come back in the same paint the canvas leaves
        flushSync(() => setRenderer("svg"));
        const now = Date.now();
        const losses = contextLosses.current.filter((at) => now - at < CONTEXT_LOSS_WINDOW_MS);
        losses.push(now);
        contextLosses.current = losses;
        if (losses.length <= MAX_CONTEXT_RESTORES) {
          restoreTimer = window.setTimeout(
            () => setSceneEpoch((epoch) => epoch + 1),
            CONTEXT_RESTORE_DELAY_MS,
          );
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
      const resize =
        typeof ResizeObserver === "undefined"
          ? null
          : new ResizeObserver(() => scene?.setSize(box.clientWidth, box.clientHeight));
      const themeObserver = new MutationObserver(() => scene?.setPalette(readPalette(box)));

      // Hover isolation lowers the SVG's [data-mark] groups; the scene mirrors their opacity, as
      // it does the collision's draw-on (data-draw) and a quadrant's cross-fade.
      // It is read on the next frame after anything that could change it (an attribute inside
      // the SVG, a transition starting, or pointer and focus moving anywhere, which covers an
      // isolation class set on an ancestor and an instant 0 ms fade-out), and then every frame
      // for as long as an animation is running on a mark.
      const readMarks = () => {
        markFrame = 0;
        mirror(scene, svg);
        if (marksAnimating(svg)) markFrame = requestAnimationFrame(readMarks);
      };
      const scheduleMarks = () => {
        if (!markFrame) markFrame = requestAnimationFrame(readMarks);
      };
      const MARK_TRIGGERS = ["pointerover", "pointerout", "focusin", "focusout"] as const;
      const markObserver = new MutationObserver((records) => {
        // The scene's own label moves are style writes too; they never change a mark's opacity
        if (
          records.some(
            (r) => !(r.target as Element).matches(".pf-det-ringno, .pf-det-label, .pf-det-key"),
          )
        ) {
          scheduleMarks();
        }
      });

      canvas.addEventListener("webglcontextlost", onContextLost);
      box.insertBefore(canvas, svg);

      void import("./eventScene")
        .then(({ createEventScene }) => {
          if (cancelled) return;
          scene = createEventScene({
            canvas,
            context,
            palette: readPalette(box),
            model: modelRef.current,
            size: [box.clientWidth, box.clientHeight],
            onLabels: (offsets) => placeLabels(svg, offsets),
            // Synchronous, so the canvas's first frame and the SVG giving way land in one paint
            onFirstFrame: () => {
              if (!cancelled) flushSync(() => setRenderer("webgl"));
            },
          });
          sceneRef.current = scene;
          // Before the scene's first frame, so it never shows a state the SVG is not in
          mirror(scene, svg);
          themeObserver.observe(document.documentElement, {
            attributes: true,
            attributeFilter: ["data-theme"],
          });
          // childList: a new model brings new mark groups to read
          markObserver.observe(svg, { attributes: true, childList: true, subtree: true });
          svg.addEventListener("transitionrun", scheduleMarks);
          for (const type of MARK_TRIGGERS) document.addEventListener(type, scheduleMarks);
          document.addEventListener("visibilitychange", updateVisible);
          visibility?.observe(box);
          resize?.observe(box);
        })
        .catch(() => {
          // The scene chunk failed to load or initialise: keep the SVG and free the context
          release();
          context.getExtension("WEBGL_lose_context")?.loseContext();
          canvas.remove();
        });

      return () => {
        cancelled = true;
        window.clearTimeout(restoreTimer);
        cancelAnimationFrame(markFrame);
        themeObserver.disconnect();
        markObserver.disconnect();
        visibility?.disconnect();
        resize?.disconnect();
        svg.removeEventListener("transitionrun", scheduleMarks);
        for (const type of MARK_TRIGGERS) document.removeEventListener(type, scheduleMarks);
        document.removeEventListener("visibilitychange", updateVisible);
        canvas.removeEventListener("webglcontextlost", onContextLost);
        if (scene) release();
        else context.getExtension("WEBGL_lose_context")?.loseContext();
        canvas.remove();
      };
    };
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
  }, [reducedMotion, sceneEpoch]);

  // Pointer tilt and drag, mouse only: touch devices keep the rest tilt (§8.3)
  const normalised = (event: React.PointerEvent<HTMLDivElement>): [number, number] => {
    const rect = event.currentTarget.getBoundingClientRect();
    return [
      ((event.clientX - rect.left) / rect.width) * 2 - 1,
      ((event.clientY - rect.top) / rect.height) * 2 - 1,
    ];
  };
  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const scene = sceneRef.current;
    if (event.pointerType !== "mouse" || !scene) return;
    scene.setPointer(...normalised(event));
    const drag = dragRef.current;
    if (!drag) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.active && Math.hypot(dx, dy) > DRAG_THRESHOLD) {
      drag.active = true;
      event.currentTarget.setPointerCapture?.(drag.id);
    }
    const rect = event.currentTarget.getBoundingClientRect();
    if (drag.active) scene.setDrag((dx / rect.width) * 2, (dy / rect.height) * 2);
  };
  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.pointerType !== "mouse" || event.button !== 0 || !sceneRef.current) return;
    dragRef.current = { x: event.clientX, y: event.clientY, id: event.pointerId, active: false };
  };
  const endDrag = () => {
    if (dragRef.current?.active) sceneRef.current?.setDrag(0, 0);
    dragRef.current = null;
  };

  return (
    <div
      ref={boxRef}
      className={className ? `pf-det-box ${className}` : "pf-det-box"}
      data-renderer={renderer}
      onPointerMove={onPointerMove}
      onPointerDown={onPointerDown}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onPointerLeave={() => {
        endDrag();
        sceneRef.current?.setPointer(0, 0);
      }}
    >
      <EventDisplaySvg model={model} />
    </div>
  );
}
