import type { Track } from "./eventDisplay/model";

export type { Track };

/**
 * The four validation tracks (design spec §6.2, §7.4) in chip order, with each track's example
 * request for the field's placeholder. The detector quadrants come from eventDisplay/.
 *
 * Only the Connected ISV example comes from the product spec (§14); the other three follow its
 * pattern and are open item O-3 for Partner Engineering to confirm.
 */
export interface TrackInfo {
  id: Track;
  label: string;
  placeholder: string;
}

export const TRACKS: readonly TrackInfo[] = [
  {
    id: "connected_isv",
    label: "Connected ISV",
    placeholder: "Validate my connector repo for Connected ISV",
  },
  { id: "mcpm", label: "MCPM", placeholder: "Validate my MCP server for MCPM" },
  { id: "built_on", label: "Built-On", placeholder: "Validate my product for Built-On" },
  {
    id: "delta_sharing",
    label: "Delta Sharing",
    placeholder: "Validate my share for Delta Sharing",
  },
];

export function isTrack(value: unknown): value is Track {
  return TRACKS.some((t) => t.id === value);
}

export function trackInfo(track: Track | null): TrackInfo | null {
  return TRACKS.find((t) => t.id === track) ?? null;
}
