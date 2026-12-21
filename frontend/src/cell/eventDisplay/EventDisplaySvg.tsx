import { useId, useMemo } from "react";
import {
  CORE_RADIUS,
  LABEL_ARCS,
  LABEL_POSITION,
  OUTER_BAND,
  RING_RADII,
  VIEW_BOX,
  bandDividers,
  layoutEvent,
  moduleBand,
  quadrantDividers,
  quadrantPath,
  ringNumberAt,
  type Placement,
  type RingNumber,
} from "./geometry";
import { TRACKS, describeEvent, type Agent, type EventModel } from "./model";
import "./eventDisplay.styles.css";

const RUN_CLASS: Record<Agent, string> = {
  claude: "pf-det-run pf-det-run-claude",
  codex: "pf-det-run pf-det-run-codex",
};
/**
 * A judge flag's branch (#169). Its own class, so hover isolation and the scene's opacity mirror
 * can tell it from a stop's branch; the WebGL scene draws it and its outlines in depth (#152).
 */
const FLAG_RUN_CLASS: Record<Agent, string> = {
  claude: "pf-det-flag-run pf-det-run-claude",
  codex: "pf-det-flag-run pf-det-run-codex",
};

const RINGS = RING_RADII.map((_, i) => (i + 1) as RingNumber);
const f = (n: number) => n.toFixed(1);

function Block({ className, at }: { className: string; at: Placement }) {
  return (
    <rect
      className={className}
      x={at.x}
      y={at.y}
      width={at.width}
      height={at.height}
      transform={`rotate(${f(at.rotation)})`}
    />
  );
}

export interface EventDisplaySvgProps {
  model: EventModel;
  className?: string;
}

/**
 * The detector drawn in SVG (design spec §3, §8.1, §8.3): five guardrail rings around the Sandbox
 * core, the run-folder band, the four track quadrants and, from the model, every run, stopped
 * action and landed result. Colours come from the --pf-* tokens, so both themes are the same
 * drawing. Each run's or stop's marks sit in one `g[data-mark=<id>][data-kind][data-agent]`,
 * which is what hover isolation and the readout rows targeted on the retired Home page. The
 * Floor draws it empty (the first-run stage, the Guardrails sheet); its sheet is
 * eventDisplay.styles.css.
 */
export function EventDisplaySvg({ model, className }: EventDisplaySvgProps) {
  // Two detectors can share a page (the stage and the guardrails section): keep path ids unique
  const uid = useId();
  const arcId = { top: `${uid}-arc-top`, bottom: `${uid}-arc-bottom` };
  const { runs, stops, flags } = useMemo(() => layoutEvent(model), [model]);

  return (
    <svg
      className={className ? `pf-det ${className}` : "pf-det"}
      viewBox={VIEW_BOX}
      role="img"
      aria-label={describeEvent(model)}
    >
      <defs>
        <path id={arcId.top} d={LABEL_ARCS.top} />
        <path id={arcId.bottom} d={LABEL_ARCS.bottom} />
      </defs>
      {/* All four quadrants, so pressing a chip cross-fades the highlight (§9, eventDisplay.styles.css) */}
      {TRACKS.map(({ id }) => (
        <path
          key={id}
          className={id === model.track ? "pf-det-quad pf-det-sector-on" : "pf-det-quad"}
          data-track={id}
          d={quadrantPath(id)}
        />
      ))}
      {RINGS.map((n) => {
        const band = moduleBand(n);
        const [x, y] = ringNumberAt(n);
        return (
          <g key={n}>
            <circle
              className="pf-det-module"
              r={band.radius}
              strokeDasharray={band.dashArray.map(f).join(" ")}
              strokeDashoffset={f(band.dashOffset)}
            />
            <circle
              className={n === 5 ? "pf-det-ring-strong" : "pf-det-ring"}
              r={RING_RADII[n - 1]}
            />
            <text className="pf-det-ringno" x={f(x)} y={f(y)}>
              {n}
            </text>
          </g>
        );
      })}
      <circle className="pf-det-ring-strong" r={OUTER_BAND.inner} />
      <circle className="pf-det-ring" r={OUTER_BAND.outer} />
      {bandDividers().map((d) => (
        <path key={d} className="pf-det-ring" d={d} />
      ))}
      {quadrantDividers().map((d) => (
        <path key={d} className="pf-det-sector" d={d} />
      ))}
      {TRACKS.map(({ id, label }) => (
        <text
          key={id}
          className={id === model.track ? "pf-det-label pf-det-label-on" : "pf-det-label"}
        >
          <textPath
            href={`#${arcId[LABEL_POSITION[id].arc]}`}
            startOffset={LABEL_POSITION[id].offset}
            textAnchor="middle"
          >
            {label.toUpperCase()}
          </textPath>
        </text>
      ))}
      <circle className="pf-det-core" r={CORE_RADIUS} />
      {runs.map((run) => (
        <g key={run.id} data-mark={run.id} data-kind="run" data-agent={run.agent}>
          <path
            className={
              run.state === "drafted"
                ? `${RUN_CLASS[run.agent]} pf-det-run-drafted`
                : RUN_CLASS[run.agent]
            }
            d={run.arc.d}
          />
          {run.result && <Block className="pf-det-hit" at={run.result} />}
          {run.halt && <Block className="pf-det-halt" at={run.halt} />}
        </g>
      ))}
      {stops.map((stop) => (
        <g key={stop.id} data-mark={stop.id} data-kind="stop" data-agent={stop.agent}>
          <path className={RUN_CLASS[stop.agent]} d={stop.arc.d} />
          <text
            className="pf-det-key"
            textAnchor="middle"
            x={f(stop.keyAt[0])}
            y={f(stop.keyAt[1])}
          >
            {stop.key}
          </text>
          {stop.bars.map((bar) => (
            <Block key={bar.y} className="pf-det-dep" at={bar} />
          ))}
        </g>
      ))}
      {/* After the stops: the scene moves the stops' keys by index and has none for flags */}
      {flags.map((flag) => (
        <g key={flag.id} data-mark={flag.id} data-kind="flag" data-agent={flag.agent}>
          <path className={FLAG_RUN_CLASS[flag.agent]} d={flag.arc.d} />
          <text
            className="pf-det-key"
            textAnchor="middle"
            x={f(flag.keyAt[0])}
            y={f(flag.keyAt[1])}
          >
            {flag.key}
          </text>
          {flag.bars.map((bar) => (
            <Block key={bar.y} className="pf-det-flag" at={bar} />
          ))}
        </g>
      ))}
    </svg>
  );
}
