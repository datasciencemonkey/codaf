import { RunRow, type BayProps } from "./RunBay";

/**
 * The ledger (Floorplan spec §2.3): one line per finished run, on the same row as every other
 * list (#293, `RunRow`). A shipped run shows its pull request (and, once GitHub says so, merged
 * or closed), its evidence pack and the pack's verdict; a stopped one says where it stopped and
 * offers Try again. Expanded, both open the same `RunDetail` as a working bay.
 */

export function ShippedRow(props: BayProps) {
  return <RunRow {...props} section="shipped" />;
}

export function StoppedRow(props: BayProps) {
  return <RunRow {...props} section="stopped" />;
}
