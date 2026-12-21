/*
 * Ported from Magic UI's Interactive Grid Pattern
 * (https://magicui.design/docs/components/interactive-grid-pattern; source:
 * github.com/magicuidesign/magicui, apps/www/registry/magicui/interactive-grid-pattern.tsx).
 *
 * MIT License
 *
 * Copyright (c) Magic UI
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore, type RefObject } from "react";
import { cellAt, dimAll, GRID_CELL, gridPhase, lightCell, settle, type LitCell } from "./homeGrid";

/**
 * Home's grid (#271): the plan's hairline grid, and the cell under the pointer lights as it
 * passes, fading out behind it. The port keeps Magic UI's look (hairline squares, a quick fill
 * in and a slow fade out) and changes how it is built, for the Floorplan's rules:
 *
 * - The lines are one SVG `<pattern>`, not a `<rect>` per square, so the page draws the same
 *   number of elements at any width. Only lit cells are elements, at most `MAX_LIT`.
 * - The pointer is read on the host (the page), not per square, so the grid sits under the
 *   content with `pointer-events: none` and never takes a click, a selection or a hover.
 * - Nothing runs at rest: no timer and no frame loop. A move that stays in its cell sets no
 *   state; the fades are CSS transitions, and a faded cell leaves on its own `transitionend`.
 * - Mouse and pen only (a touch scroll lights nothing), and with reduced motion the grid is
 *   drawn but never lit.
 * - Lines run through the Floor column's edge (`alignRef`) and along the top of `stopRef`,
 *   where the grid ends, so the plan and the page share one set of lines.
 * - Plain CSS on the app's tokens instead of Tailwind and `cn` (`home.styles.css`), so it
 *   follows the light and dark themes. Decorative: `aria-hidden`.
 *
 * It fills its parent (the page), whose pointer moves light the cells. Render it after the
 * elements `alignRef` and `stopRef` point into: React attaches their refs before this
 * component's layout effect only when they come first in the tree.
 */
export interface InteractiveGridProps {
  /** A line runs along this element's left edge (the Floor column's). */
  alignRef: RefObject<HTMLElement | null>;
  /** The grid ends at this element's top edge, on a line; nothing lights at or below it. */
  stopRef: RefObject<HTMLElement | null>;
}

const REDUCE = "(prefers-reduced-motion: reduce)";

function subscribeReduce(onChange: () => void) {
  if (typeof window.matchMedia !== "function") return () => {};
  const list = window.matchMedia(REDUCE);
  list.addEventListener("change", onChange);
  return () => list.removeEventListener("change", onChange);
}

const reduced = () => typeof window.matchMedia === "function" && window.matchMedia(REDUCE).matches;

/** Two crop corners on the cell's own lines, top left and bottom right, as on an approval card. */
const CORNERS = `M1 12V1H12M${GRID_CELL - 11} ${GRID_CELL}H${GRID_CELL}V${GRID_CELL - 11}`;

export function InteractiveGrid({ alignRef, stopRef }: InteractiveGridProps) {
  const patternId = `home-grid-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const still = useSyncExternalStore(subscribeReduce, reduced, () => false);
  const [origin, setOrigin] = useState({ x: 0, y: 0, stopRow: Number.POSITIVE_INFINITY });
  const [trail, setTrail] = useState<LitCell[]>([]);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const current = useRef<string | null>(null);

  // Where the lines fall: measured when the page or the strip resizes, never per frame
  useLayoutEffect(() => {
    const host = svgRef.current?.parentElement;
    if (!host) return;
    const measure = () => {
      const box = host.getBoundingClientRect();
      const left = (alignRef.current?.getBoundingClientRect().left ?? box.left) - box.left;
      const stop = stopRef.current ? stopRef.current.getBoundingClientRect().top - box.top : null;
      const y = stop === null ? 0 : gridPhase(stop);
      setOrigin({
        x: gridPhase(left),
        y,
        stopRow: stop === null ? Number.POSITIVE_INFINITY : Math.round((stop - y) / GRID_CELL),
      });
    };
    measure();
    if (typeof ResizeObserver !== "function") return;
    const observer = new ResizeObserver(measure);
    observer.observe(host);
    if (stopRef.current) observer.observe(stopRef.current);
    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [alignRef, stopRef]);

  useEffect(() => {
    const host = svgRef.current?.parentElement;
    if (!host || still) {
      setTrail([]);
      current.current = null;
      return;
    }
    const leave = () => {
      if (current.current === null) return;
      current.current = null;
      setTrail(dimAll);
    };
    const move = (e: PointerEvent) => {
      if (e.pointerType === "touch") return;
      const box = svgRef.current?.getBoundingClientRect();
      if (!box) return;
      const cell = cellAt(e.clientX - box.left, e.clientY - box.top, origin);
      if (cell.row >= origin.stopRow) return leave();
      const key = `${cell.col}:${cell.row}`;
      if (key === current.current) return;
      current.current = key;
      setTrail((t) => lightCell(t, cell));
    };
    host.addEventListener("pointermove", move);
    host.addEventListener("pointerleave", leave);
    return () => {
      host.removeEventListener("pointermove", move);
      host.removeEventListener("pointerleave", leave);
    };
  }, [still, origin]);

  const settled = useCallback((key: string) => setTrail((t) => settle(t, key)), []);
  const lit = trail.find((c) => c.lit) ?? null;
  const at = (c: LitCell) => ({ x: origin.x + c.col * GRID_CELL, y: origin.y + c.row * GRID_CELL });

  return (
    <svg className="fp-grid" ref={svgRef} aria-hidden="true" focusable="false" data-still={still || undefined}>
      <defs>
        <pattern id={patternId} width={GRID_CELL} height={GRID_CELL} patternUnits="userSpaceOnUse" x={origin.x} y={origin.y}>
          <path className="fp-grid-line" d={`M${GRID_CELL} 0.5H0.5V${GRID_CELL}`} />
        </pattern>
      </defs>
      <rect width="100%" height="100%" fill={`url(#${patternId})`} />
      {trail.map((c) => (
        <rect
          key={c.key}
          className="fp-grid-cell"
          data-lit={c.lit || undefined}
          x={at(c).x + 1}
          y={at(c).y + 1}
          width={GRID_CELL - 1}
          height={GRID_CELL - 1}
          onTransitionEnd={() => settled(c.key)}
        />
      ))}
      {/* Mounted only while a cell is lit, so the corners come back in place, never gliding in */}
      {lit && (
        <path
          className="fp-grid-mark"
          d={CORNERS}
          style={{ transform: `translate(${at(lit).x}px, ${at(lit).y}px)` }}
        />
      )}
    </svg>
  );
}
