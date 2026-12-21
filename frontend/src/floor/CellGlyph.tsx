import type { Point } from "../home/eventDisplay/geometry";
import { BAND, RINGS, TICK, VIEW, CORE, bandBlock, layoutCell, ringArc } from "../cell/cellGeometry";
import { runToCellModel, type CellRun } from "../cell/runToCellModel";
import "./runs.styles.css";

/**
 * The Cell as a static picture (Floorplan spec §4.3, S1): the detector seen end-on, drawn for
 * one run. The core is the run's Sandbox; five rings are the guardrail layers; the outer band
 * is where results land. The run's line leaves the core in its agent's colour and reaches as
 * far as the run has got; amber marks the guardrails that fired (a bar on ring 2 for a blocked
 * command, a solid arc on ring 3 for blocked content, a thin one for content flagged and let
 * through); the line is dashed while the run waits for the owner; a solid block lands on the
 * band for a pull request, an amber one when the run stops.
 *
 * Every bay carries it at 40 px as decoration (the row says the same in words). The focused bay
 * mounts the live WebGL Cell (`cell/LiveCell`, S8), which draws this same picture in depth from
 * the same model and geometry (`cell/runToCellModel`, `cell/cellGeometry`) and keeps this SVG as
 * its accessible picture and its fallback.
 */

const f = (n: number) => n.toFixed(2);
const at = (r: number, deg: number): Point => [r * Math.cos((deg * Math.PI) / 180), r * Math.sin((deg * Math.PI) / 180)];

export function CellGlyph({ run, size = 40, described = false }: { run: CellRun; size?: number; described?: boolean }) {
  // One drawn pixel, in view-box units, so a 40 px bay and the 200 px focused Cell stay crisp
  const px = VIEW / size;
  const model = runToCellModel(run);
  const { path: arc, guards, block } = layoutCell(model);
  const end = arc?.end ?? ([0, 0] as Point);

  return (
    <svg
      className="fp-cell"
      viewBox={`-50 -50 ${VIEW} ${VIEW}`}
      width={size}
      height={size}
      fill="none"
      data-agent={run.agent}
      {...(described ? { role: "img", "aria-label": model.description } : { "aria-hidden": true, focusable: false })}
    >
      <g className="fp-cell-rings" strokeWidth={px}>
        {RINGS.map((r) => (
          <circle key={r} r={r} />
        ))}
        <circle r={BAND.inner} />
        <circle r={BAND.outer} />
      </g>
      {described && (
        // Registration ticks at the four quarters: the picture is a plan, drawn to a frame
        <g className="fp-cell-tick" strokeWidth={px}>
          {[0, 90, 180, 270].map((deg) => {
            const [[x1, y1], [x2, y2]] = [at(TICK.from, deg), at(TICK.to, deg)];
            return <line key={deg} x1={f(x1)} y1={f(y1)} x2={f(x2)} y2={f(y2)} />;
          })}
        </g>
      )}
      {arc && (
        <path
          data-part="line"
          className="fp-cell-line"
          data-agent={run.agent}
          data-waiting={model.waiting || undefined}
          d={arc.d}
          strokeWidth={1.5 * px}
          strokeLinecap="round"
          strokeDasharray={model.waiting ? `${3 * px} ${2.5 * px}` : undefined}
        />
      )}
      <circle
        data-part="core"
        className="fp-cell-core"
        data-started={model.started || undefined}
        r={CORE}
        strokeWidth={px}
        strokeDasharray={model.started ? undefined : `${2 * px} ${2 * px}`}
      />
      {guards.map((g) => (
        <path key={g.part} data-part={g.part} className="fp-cell-guard" d={ringArc(g.radius, g.angle, g.span)} strokeWidth={g.weight * px} />
      ))}
      {arc && <circle data-part="head" className="fp-cell-head" data-agent={run.agent} cx={f(end[0])} cy={f(end[1])} r={2 * px} />}
      {block && <path data-part={block.part} className={block.part === "landed" ? "fp-cell-landed" : "fp-cell-stopped"} d={bandBlock(block.angle, block.span)} />}
    </svg>
  );
}
