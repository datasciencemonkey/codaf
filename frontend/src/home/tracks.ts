/**
 * The four validation tracks (design spec §3, §6.2, §7.4) in chip order.
 *
 * `quadrant` is the detector quadrant the track owns, as the start angle of its 90° sector in
 * SVG degrees (0° points right, negative is upward): upper right Connected ISV, upper left MCPM,
 * lower left Built-On, lower right Delta Sharing.
 *
 * Only the Connected ISV example comes from the product spec (§14); the other three follow its
 * pattern and are open item O-3 for Partner Engineering to confirm.
 */
export type Track = "connected_isv" | "mcpm" | "built_on" | "delta_sharing";

export interface TrackInfo {
  id: Track;
  label: string;
  placeholder: string;
  quadrant: number;
}

export const TRACKS: readonly TrackInfo[] = [
  {
    id: "connected_isv",
    label: "Connected ISV",
    placeholder: "Validate my connector repo for Connected ISV",
    quadrant: -90,
  },
  { id: "mcpm", label: "MCPM", placeholder: "Validate my MCP server for MCPM", quadrant: 180 },
  {
    id: "built_on",
    label: "Built-On",
    placeholder: "Validate my product for Built-On",
    quadrant: 90,
  },
  {
    id: "delta_sharing",
    label: "Delta Sharing",
    placeholder: "Validate my share for Delta Sharing",
    quadrant: 0,
  },
];

export function isTrack(value: unknown): value is Track {
  return TRACKS.some((t) => t.id === value);
}

export function trackInfo(track: Track | null): TrackInfo | null {
  return TRACKS.find((t) => t.id === track) ?? null;
}
