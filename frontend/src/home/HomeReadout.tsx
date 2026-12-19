import type { ReactNode } from "react";
import {
  AGENT_LABEL,
  LAYER_LABEL,
  summarizeEvent,
  type Agent,
  type EventModel,
  type EventStop,
} from "./eventDisplay/model";

/**
 * Home's readout (design spec §6.2, §15): the illustrative event as a real table, so the facts
 * the detector draws are there without the picture. Each row isolates its marks in the stage
 * detector while it is hovered or focused, and a run hovered in the detector lights its row.
 *
 * A row is keyed by what it lists: `agent:<agent>` (that agent's runs), `mark:<id>` (one
 * stopped action) or `landed` (the result blocks).
 */
export type IsolateKey = `agent:${Agent}` | `mark:${string}` | "landed";

/** What each illustrative stop was. The model only knows its layer and key letter. */
const STOP_WHAT: Record<string, ReactNode> = {
  "stop-a": "DROP SCHEMA",
  "stop-b": (
    <>
      README, injection <span className="pf-num">0.99</span>
    </>
  ),
};

const VERDICT: Record<EventStop["layer"], string> = { 2: "Denied", 3: "Blocked" };

const SWATCH = {
  claude: "pf-sw pf-sw-claude",
  codex: "pf-sw pf-sw-codex",
  stop: "pf-sw pf-sw-stop",
  hit: "pf-sw pf-sw-hit",
} as const;

export interface ReadoutRow {
  key: IsolateKey;
  swatch: keyof typeof SWATCH;
  name: ReactNode;
  value: string;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The rows, from the same counts the detector's accessible name uses (`summarizeEvent`). */
export function readoutRows(model: EventModel): ReadoutRow[] {
  const s = summarizeEvent(model);
  const rows: ReadoutRow[] = [];
  for (const agent of Object.keys(s.runs) as Agent[]) {
    if (s.runs[agent] === 0) continue;
    rows.push({
      key: `agent:${agent}`,
      swatch: agent,
      name: AGENT_LABEL[agent],
      value: plural(s.runs[agent], "run", "runs"),
    });
  }
  for (const stop of s.stops) {
    rows.push({
      key: `mark:${stop.id}`,
      swatch: "stop",
      name: (
        <>
          <span className="pf-num">{stop.key}</span> {STOP_WHAT[stop.id] ?? LAYER_LABEL[stop.layer]}
        </>
      ),
      value: `${VERDICT[stop.layer]} at layer ${stop.layer}`,
    });
  }
  if (s.landed > 0) {
    rows.push({ key: "landed", swatch: "hit", name: "Results landed", value: String(s.landed) });
  }
  return rows;
}

/** The readout row a detector mark group belongs to. */
export function markKey(group: Element): IsolateKey {
  return group.getAttribute("data-kind") === "stop"
    ? `mark:${group.getAttribute("data-mark")}`
    : `agent:${group.getAttribute("data-agent") as Agent}`;
}

/**
 * Drop every mark group but the isolated ones to 25 % (home.css): `data-dim="all"` fades the
 * whole group, `data-dim="line"` keeps its result block. `null` restores everything.
 */
export function applyIsolation(root: Element | null, key: IsolateKey | null): void {
  if (!root) return;
  for (const group of root.querySelectorAll("[data-mark]")) {
    let dim: "all" | "line" | null = null;
    if (key === "landed") dim = group.querySelector(".pf-det-hit") ? "line" : "all";
    else if (key !== null && markKey(group) !== key) dim = "all";
    if (dim) group.setAttribute("data-dim", dim);
    else group.removeAttribute("data-dim");
  }
}

export interface HomeReadoutProps {
  rows: ReadoutRow[];
  isolated: IsolateKey | null;
  /** The row under the pointer, or null when it leaves. */
  onHover: (key: IsolateKey | null) => void;
  /** The row with keyboard focus, or null on blur. */
  onFocus: (key: IsolateKey | null) => void;
}

export function HomeReadout({ rows, isolated, onHover, onFocus }: HomeReadoutProps) {
  return (
    <table className="pf-readout pf-readout-home">
      {/* §3: the drawing is an illustration, and says so */}
      <caption className="pf-readout-head">
        <span className="pf-label">Illustrative run</span>{" "}
        <span className="pf-label">Synthetic data</span>
      </caption>
      <tbody>
        {rows.map((row) => (
          <tr
            key={row.key}
            className={row.key === isolated ? "pf-readout-row is-on" : "pf-readout-row"}
            tabIndex={0}
            onPointerEnter={() => onHover(row.key)}
            onPointerLeave={() => onHover(null)}
            onFocus={() => onFocus(row.key)}
            onBlur={() => onFocus(null)}
          >
            <th scope="row">
              <i className={SWATCH[row.swatch]} aria-hidden="true" />
              {row.name}
            </th>
            <td>{row.value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
