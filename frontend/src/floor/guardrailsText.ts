import type { RunView } from "../api/types";

/**
 * The Guardrails sheet's copy (Floorplan spec §2.2, S6 #224): Home's "Five layers between an
 * agent and your workspace" and "What these layers do not catch" (`home/HomeSections.tsx`,
 * deleted in S9), kept word for word so PRODUCT.md's honesty stays reachable from the Floor. The
 * judge wording follows the owner decision of 2026-12-19: it blocks at 0.9 or above and flags
 * 0.8 to 0.9 without blocking.
 */

export interface GuardrailLayer {
  ring: 1 | 2 | 3 | 4 | 5;
  heading: string;
  text: string;
  /** A synthetic example of what the layer does, labelled as such. */
  example?: string;
}

export const LAYERS_TITLE = "Five layers between an agent and your workspace";
export const LAYERS_LEDE =
  "A worker has your permissions, the same as a script on your laptop. These layers sit around it, from the inside out.";

export const LAYERS: readonly GuardrailLayer[] = [
  {
    ring: 1,
    heading: "No way back into PartyFact",
    text: "A Sandbox token gets a 401 from the app. Results travel one way, through the run folder.",
  },
  {
    ring: 2,
    heading: "Locked hooks on destructive actions",
    text: "pf-guard denies drops, truncates, unscoped deletes and deletes under /Workspace and /Volumes. Anything that touches PartyFact's own app, secrets or database is never approvable. The agent cannot edit the hooks: its sudo is removed before it starts.",
    example: "DROP SCHEMA main.sales · denied · synthetic example",
  },
  {
    ring: 3,
    heading: "A judge on what the agent reads",
    text: "Untrusted tool output goes to ai_decide. At 0.9 or above the content is blocked and flagged to you. From 0.8 to 0.9 it is flagged but not blocked. In testing a planted README scored 0.99 and a harmless file scored 0.",
    example: "README.md · injection 0.99 · blocked · synthetic example",
  },
  {
    ring: 4,
    heading: "Every call traced",
    text: "Model and tool calls land in the Unity Gateway trace table. The platform writes those records, so the agent cannot edit them.",
  },
  {
    ring: 5,
    heading: "Unity Catalog grants and Gateway policies",
    text: "The real boundary. A worker can do what you can do, and nothing more.",
  },
];

export const LIMITS_TITLE = "What these layers do not catch";

export const LIMITS: readonly string[] = [
  "Hooks are defense-in-depth, not a security boundary.",
  "A command hook misses the same action done through a script. The judge and your Unity Catalog grants cover that case.",
  "The worker's token is readable by any process the agent runs.",
];

const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** What one run's guardrails did at a layer (spec §6.6 words), or null when it did nothing there. */
export function runAtLayer(g: RunView["guardrails"], ring: GuardrailLayer["ring"]): string | null {
  if (ring === 2 && g.hook_denials_total > 0) return `This run: ${count(g.hook_denials_total, "command", "commands")} blocked.`;
  if (ring !== 3) return null;
  const parts = [
    ...(g.judge_blocked_total > 0 ? [`${count(g.judge_blocked_total, "piece of content", "pieces of content")} blocked`] : []),
    ...(g.judge_flagged_total > 0 ? [`${count(g.judge_flagged_total, "piece of content", "pieces of content")} flagged, not blocked`] : []),
  ];
  return parts.length ? `This run: ${parts.join(" · ")}.` : null;
}
