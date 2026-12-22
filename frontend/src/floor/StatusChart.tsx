import { createContext, lazy, Suspense, useContext, type ComponentType, type ReactNode } from "react";
import type { RunsView, RunView } from "../api/types";
import type { ChartVariant } from "./floorRoute";

/**
 * The status chart (#320), as MOCK-UPS for the owner to pick from: three drawings of the same
 * numbers, chosen with `&chart=a|b|c` on a fake scenario. Throwaway: the one that is picked is
 * built properly (its own tests, hover and focus layer, table view, motion) and the rest go.
 *
 *   a  Title block: three figures in ruled cells, then seven columns.
 *   b  Tally: every run is its own state mark in a row; every pull request is a block on its day.
 *   c  Day line: the numbers as one sentence over a seven-day profile, drawn like a section.
 *
 * The same chart, smaller, stands in each repo lane's header.
 */
/*
 * This module is the seam only: no drawing and no stylesheet. The drawings
 * (`StatusChartDrawings.tsx`, with `statusChart.styles.css`) load when a variant is asked for,
 * in a development build, so the Floor without `&chart=` (every test, and production) pays
 * nothing for the mock-ups.
 */

export interface LaneChartProps {
  repo: string;
  needsYou: number;
  working: readonly RunView[];
}

export interface ChartScope {
  variant: ChartVariant;
  shipped: RunView[];
  knownSince: number | null;
  now: number;
  /** The tallest day of any one repo: every lane draws on this one scale. */
  laneMax: number;
  /** The lane header's chart, from the drawings. */
  Lane: ComponentType<LaneChartProps>;
}

export const StatusChartScope = createContext<ChartScope | null>(null);

export interface StatusChartMockProps {
  /** Which mock-up; undefined draws nothing and adds nothing. */
  variant: ChartVariant | undefined;
  view: RunsView | null;
  working: readonly RunView[];
  needsYou: number;
  now: number;
  /** Needs you and the runs: the lanes among them read the chart's scope. */
  children: ReactNode;
}

const Charted = import.meta.env.DEV ? lazy(() => import("./StatusChartDrawings")) : null;

/** The chart at the top of the Floor, then the Floor itself (whose lanes carry the small one). */
export function StatusChartMock(props: StatusChartMockProps) {
  if (!Charted || !props.variant) return <>{props.children}</>;
  return (
    <Suspense fallback={null}>
      <Charted {...props} variant={props.variant} />
    </Suspense>
  );
}

/**
 * A repo lane's own chart (#320 mock-ups), in place of its counts line: the same drawing as the
 * one at the top of the Floor, smaller, for that repo alone. Null when no mock-up is on, so the
 * lane keeps its counts.
 */
export function useLaneChart(props: LaneChartProps): ReactNode {
  const scope = useContext(StatusChartScope);
  return scope ? <scope.Lane {...props} /> : null;
}
