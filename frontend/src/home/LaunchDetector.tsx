import { useId } from "react";
import { TRACKS, type Track } from "./tracks";

/**
 * The empty detector on Launch (design spec §7.1, §8.1): rings, module bands, the outer band,
 * quadrants and their names. No runs: Launch draws nothing that does not exist (§3, §11).
 *
 * Ported from the drawing code in docs/design/home-launch/reference.src.html. Package 2 (#148)
 * owns the shared event display (`eventDisplay/`); once it lands, Launch can pass it an empty
 * EventModel instead, keeping `data-track` and the ring-1 pulse.
 */

const RINGS = [64, 118, 172, 226, 280, 334];
const OUTER = [352, 392];
const rad = (d: number) => (d * Math.PI) / 180;
const f = (n: number) => n.toFixed(1);
const at = (r: number, a: number): [number, number] => [r * Math.cos(rad(a)), r * Math.sin(rad(a))];

function sector(a0: number): string {
  const a1 = a0 + 90;
  const [p0, p1, q0, q1] = [at(OUTER[1], a0), at(OUTER[1], a1), at(RINGS[0], a1), at(RINGS[0], a0)];
  return (
    `M${f(p0[0])} ${f(p0[1])}A${OUTER[1]} ${OUTER[1]} 0 0 1 ${f(p1[0])} ${f(p1[1])}` +
    `L${f(q0[0])} ${f(q0[1])}A${RINGS[0]} ${RINGS[0]} 0 0 0 ${f(q1[0])} ${f(q1[1])}Z`
  );
}

/** Quadrant names on the outer arcs: [track, top arc?, offset along the arc]. */
const NAMES: [Track, boolean, string][] = [
  ["mcpm", true, "25%"],
  ["connected_isv", true, "75%"],
  ["built_on", false, "25%"],
  ["delta_sharing", false, "75%"],
];

export interface LaunchDetectorProps {
  /** The pressed track's quadrant is highlighted; null ("Not sure yet") highlights none. */
  track: Track | null;
  /** Ring 1 pulses while a sign-in code is issued (§7.2). */
  pulse: boolean;
}

export function LaunchDetector({ track, pulse }: LaunchDetectorProps) {
  const id = useId().replace(/:/g, "");
  const top = `${id}-arc-top`;
  const bottom = `${id}-arc-bottom`;
  return (
    <div className="pf-detector" data-track={track ?? "none"} data-pulse={pulse ? "ring-1" : undefined}>
      <svg
        viewBox="-410 -410 820 820"
        role="img"
        aria-label="The detector: five guardrail rings and the four validation-track quadrants. No runs yet."
      >
        {TRACKS.map((t) => (
          <path key={t.id} className={t.id === track ? "pf-det-sector is-on" : "pf-det-sector"} d={sector(t.quadrant)} />
        ))}
        {RINGS.slice(1).map((r, i) => {
          const n = i + 1;
          const circumference = 2 * Math.PI * (r + 10);
          const seg = circumference / (10 + n * 6);
          const [lx, ly] = at(r + 3, 90);
          return (
            <g key={r}>
              <circle
                className="pf-det-module"
                r={r + 10}
                strokeDasharray={`${f(seg * 0.78)} ${f(seg * 0.22)}`}
                // The reference rotates the band 11n degrees; shifting the dashes instead keeps
                // the circle's box square, so it never measures wider than the detector
                strokeDashoffset={f((-n * 11 * circumference) / 360)}
              />
              <circle className={n === 5 ? "pf-det-ring is-strong" : n === 1 ? "pf-det-ring is-first" : "pf-det-ring"} r={r} />
              <text className="pf-det-ringno" x={f(lx + 5)} y={f(ly + 13)}>
                {n}
              </text>
            </g>
          );
        })}
        <circle className="pf-det-ring is-strong" r={OUTER[0]} />
        <circle className="pf-det-ring" r={OUTER[1]} />
        <path
          className="pf-det-ring"
          d={Array.from({ length: 48 }, (_, k) => {
            const [a, b] = [at(OUTER[0], k * 7.5), at(OUTER[1], k * 7.5)];
            return `M${f(a[0])} ${f(a[1])}L${f(b[0])} ${f(b[1])}`;
          }).join("")}
        />
        {[0, 90, 180, 270].map((a) => {
          const [p, q] = [at(RINGS[0], a), at(OUTER[1] + 14, a)];
          return <path key={a} className="pf-det-divider" d={`M${f(p[0])} ${f(p[1])}L${f(q[0])} ${f(q[1])}`} />;
        })}
        <defs>
          <path id={top} d="M-404 0A404 404 0 0 1 404 0" />
          <path id={bottom} d="M-418 0A418 418 0 0 0 418 0" />
        </defs>
        {NAMES.map(([t, isTop, offset]) => (
          <text key={t} className={t === track ? "pf-det-name is-on" : "pf-det-name"}>
            <textPath href={`#${isTop ? top : bottom}`} startOffset={offset} textAnchor="middle">
              {TRACKS.find((x) => x.id === t)!.label.toUpperCase()}
            </textPath>
          </text>
        ))}
        <circle className="pf-det-core" r={RINGS[0]} />
      </svg>
    </div>
  );
}
