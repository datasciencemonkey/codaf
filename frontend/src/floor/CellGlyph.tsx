import { runArc, type Point } from "../home/eventDisplay/geometry";
import type { RunView } from "../api/types";
import { AGENT_LABEL, guardrailWords, STATIONS, trackOf } from "./runsModel";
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
 * Every bay carries it at 40 px as decoration (the row says the same in words); the focused bay
 * draws it large with a description (S8 replaces that one with the live WebGL Cell). Same
 * geometry family as Home's detector (`runArc`), on a 100-unit view box.
 */

const VIEW = 100;
const CORE = 7;
const RINGS = [13, 19, 25, 31, 37] as const;
const BAND = { inner: 41, outer: 47 } as const;
const GOLDEN = 137.508;

type CellRun = Pick<
  RunView,
  "seq" | "agent" | "state" | "stage" | "event_count" | "guardrails" | "needs_you" | "pr" | "queue_position" | "last_event_at" | "attempt"
>;

/** How far out the line reaches: a dot for queued, ring 1 for a Sandbox, rings 2–4 while working
 * (advancing with events on a bounded scale), ring 5 publishing, the band once shipped. */
function reach(run: CellRun): number {
  switch (run.stage) {
    case "queued":
      return 0;
    case "sandbox":
      return RINGS[0];
    case "working":
      return RINGS[1] + (RINGS[3] - RINGS[1]) * Math.min(1, run.event_count / 40);
    case "publishing":
      return RINGS[4];
    default:
      return BAND.inner;
  }
}

const f = (n: number) => n.toFixed(2);
const radius = ([x, y]: Point) => Math.hypot(x, y);
const angleOf = ([x, y]: Point) => (Math.atan2(y, x) * 180) / Math.PI;
const at = (r: number, deg: number): Point => [r * Math.cos((deg * Math.PI) / 180), r * Math.sin((deg * Math.PI) / 180)];

/** An arc of the circle of radius `r`, `span` degrees either side of `deg`. */
function ringArc(r: number, deg: number, span: number): string {
  const [x1, y1] = at(r, deg - span);
  const [x2, y2] = at(r, deg + span);
  return `M${f(x1)} ${f(y1)}A${r} ${r} 0 0 1 ${f(x2)} ${f(y2)}`;
}

/** The band between the outer circles, `span` degrees either side of `deg`: a landed block. */
function bandBlock(deg: number, span: number): string {
  const { inner, outer } = BAND;
  const [a, b, c, d] = [at(inner, deg - span), at(outer, deg - span), at(outer, deg + span), at(inner, deg + span)];
  return `M${f(a[0])} ${f(a[1])}L${f(b[0])} ${f(b[1])}A${outer} ${outer} 0 0 1 ${f(c[0])} ${f(c[1])}L${f(d[0])} ${f(d[1])}A${inner} ${inner} 0 0 0 ${f(a[0])} ${f(a[1])}Z`;
}

/** The Cell in words: the same facts the picture draws. */
export function describeCell(run: CellRun): string {
  const station = STATIONS[trackOf(run, 0).reached];
  const where = run.state === "failed" ? `stopped at ${station}` : `at ${station}`;
  const guards = guardrailWords(run.guardrails);
  return [
    `${AGENT_LABEL[run.agent]} run ${where}.`,
    ...(guards.length ? [`${guards.join(" · ")}.`] : []),
    ...(run.needs_you ? ["Waiting for you."] : []),
    ...(run.pr ? [`Pull request #${run.pr.number} landed.`] : []),
  ].join(" ");
}

export function CellGlyph({ run, size = 40, described = false }: { run: CellRun; size?: number; described?: boolean }) {
  // One drawn pixel, in view-box units, so a 40 px bay and the 200 px focused Cell stay crisp
  const px = VIEW / size;
  const heading = ((run.seq * GOLDEN) % 360) - 90;
  const rEnd = reach(run);
  const arc = rEnd > 0 ? runArc(heading, (run.seq % 2 ? 1 : -1) * 64, rEnd, 32) : null;
  const end = arc?.end ?? ([0, 0] as Point);
  // Where the line crosses a ring: guardrail marks sit on the run, not at a fixed angle
  const crossing = (r: number) => {
    const p = arc?.points.find((q) => radius(q) >= r);
    return p ? angleOf(p) : heading;
  };
  const g = run.guardrails;
  const started = run.stage !== "queued";
  const landedAt = arc ? angleOf(arc.end) : heading;

  return (
    <svg
      className="fp-cell"
      viewBox={`-50 -50 ${VIEW} ${VIEW}`}
      width={size}
      height={size}
      fill="none"
      data-agent={run.agent}
      {...(described ? { role: "img", "aria-label": describeCell(run) } : { "aria-hidden": true, focusable: false })}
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
            const [[x1, y1], [x2, y2]] = [at(BAND.outer + 1.5, deg), at(50, deg)];
            return <line key={deg} x1={f(x1)} y1={f(y1)} x2={f(x2)} y2={f(y2)} />;
          })}
        </g>
      )}
      {arc && (
        <path
          data-part="line"
          className="fp-cell-line"
          data-agent={run.agent}
          data-waiting={run.needs_you ? true : undefined}
          d={arc.d}
          strokeWidth={1.5 * px}
          strokeLinecap="round"
          strokeDasharray={run.needs_you ? `${3 * px} ${2.5 * px}` : undefined}
        />
      )}
      <circle
        data-part="core"
        className="fp-cell-core"
        data-started={started || undefined}
        r={CORE}
        strokeWidth={px}
        strokeDasharray={started ? undefined : `${2 * px} ${2 * px}`}
      />
      {g.hook_denials_total > 0 && (
        <path data-part="hook" className="fp-cell-guard" d={ringArc(RINGS[1], crossing(RINGS[1]), 14)} strokeWidth={3 * px} />
      )}
      {g.judge_blocked_total > 0 && (
        <path data-part="judge-blocked" className="fp-cell-guard" d={ringArc(RINGS[2], crossing(RINGS[2]), 12)} strokeWidth={3 * px} />
      )}
      {g.judge_flagged_total > 0 && (
        <path data-part="judge-flagged" className="fp-cell-guard" d={ringArc(RINGS[2] + 2.5, crossing(RINGS[2]), 18)} strokeWidth={px} />
      )}
      {arc && <circle data-part="head" className="fp-cell-head" data-agent={run.agent} cx={f(end[0])} cy={f(end[1])} r={2 * px} />}
      {run.pr && <path data-part="landed" className="fp-cell-landed" d={bandBlock(landedAt, 7)} />}
      {run.state === "failed" && <path data-part="stopped" className="fp-cell-stopped" d={bandBlock(landedAt, 7)} />}
    </svg>
  );
}
