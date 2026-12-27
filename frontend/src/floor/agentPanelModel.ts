import type { A2UIComponentNode, PreferredWidth } from "../a2ui/A2UISurface";
import { envelopeOf } from "../api/conversation";
import type { TurnView } from "../api/types";

/**
 * The agent panel's sizes and automatic stretch (Floorplan spec §2.5), as pure state.
 *
 * - **Pill** (360 px, floating): the composer and a one-line preview. Typing or ⌘J opens it.
 * - **Dock** (400 px): at the window's right edge (#291), beside the 720 px Floor, which never reflows.
 * - **Wide** (`min(760px, 60vw)`): glass over the Floor, which dims and goes inert.
 * - **Full** (the viewport minus an 88 px rail of the active runs).
 *
 * A reply that asks for Wide (`preferredWidth`) stretches the dock. The panel never narrows on
 * its own while the owner reads: it goes back to Dock only once a later reply (the owner sent
 * the next message) finishes narrow. A manual resize turns automatic stretching off until the
 * panel is closed.
 */
export type AgentSize = "pill" | "dock" | "wide" | "full";

export interface PanelState {
  size: AgentSize;
  /** Automatic stretching is on (off after a manual resize, on again once closed). */
  auto: boolean;
  /** The reply that stretched the panel to Wide, if a reply did. */
  widenedBy: string | null;
}

export type PanelEvent =
  /** The owner resized it: a size button, the edge, or ⌘. */
  | { type: "resize"; size: AgentSize }
  /** Typing in the pill, or ⌘J */
  | { type: "open" }
  /** Collapse to the composer, or ⌘J while open: back to the pill */
  | { type: "close" }
  /** Out of the Floor's way (a run chip, the rail, Review): back to the dock, still automatic */
  | { type: "uncover" }
  /** The newest agent turn's width, as it streams */
  | { type: "reply"; turnId: string; width: PreferredWidth; done: boolean };

export const SIZES: readonly AgentSize[] = ["pill", "dock", "wide", "full"];

const CLOSED: PanelState = { size: "pill", auto: true, widenedBy: null };

export function panelReducer(state: PanelState, event: PanelEvent): PanelState {
  switch (event.type) {
    case "close":
      return state.size === "pill" && state.auto ? state : CLOSED;
    case "open":
      return state.size === "pill" ? { ...state, size: "dock" } : state;
    case "uncover":
      return state.size === "wide" || state.size === "full" ? { ...state, size: "dock", widenedBy: null } : state;
    case "resize":
      return event.size === "pill" ? CLOSED : { size: event.size, auto: false, widenedBy: null };
    case "reply": {
      if (!state.auto) return state;
      if (event.width === "wide" && state.size === "dock") {
        return { ...state, size: "wide", widenedBy: event.turnId };
      }
      const later = state.widenedBy !== null && state.widenedBy !== event.turnId;
      if (event.width === "dock" && event.done && state.size === "wide" && later) {
        return { ...state, size: "dock", widenedBy: null };
      }
      return state;
    }
  }
}

/** One size up (⤢, ⌘., the edge dragged left); Full is the widest. */
export function wider(size: AgentSize): AgentSize {
  return size === "full" ? "full" : SIZES[SIZES.indexOf(size) + 1];
}

/** One size down (⤡, the edge dragged right); Dock is the narrowest open size. */
export function narrower(size: AgentSize): AgentSize {
  return size === "dock" || size === "pill" ? "dock" : SIZES[SIZES.indexOf(size) - 1];
}

/** localStorage key: whether the owner left the panel open (dock) or closed (pill). */
export const SIZE_STORAGE_KEY = "pf-agent-panel";

/**
 * The size the panel opens at. The old Chat's hash (`agentDock`) asks for the dock; otherwise a
 * panel the owner closed stays closed; otherwise it docks where the gutter is free (`roomy`,
 * 1180 px and up) and is the pill where the dock would cover the Floor.
 */
export function initialSize({
  stored,
  agentDock,
  roomy,
}: {
  stored: string | null;
  agentDock: boolean;
  roomy: boolean;
}): AgentSize {
  if (agentDock) return "dock";
  if (stored === "pill" || stored === "dock") return stored;
  return roomy ? "dock" : "pill";
}

/** Plain words from Markdown: no marks, links as their label, one line. */
function plain(text: string): string {
  return text
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[`*_#>|]/g, "")
    .replace(/^\s*[-+]\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

function textOf(node: A2UIComponentNode, depth = 0): string[] {
  if (depth > 12) return [];
  const props = node.props ?? {};
  const own =
    (node.component === "Markdown" || node.component === "Text") && typeof props.text === "string"
      ? [plain(props.text)]
      : node.component === "Alert" && typeof props.message === "string"
        ? [plain(props.message)]
        : [];
  return [...own, ...(node.children ?? []).flatMap((c) => textOf(c, depth + 1))];
}

/** The pill's one-line preview of an agent turn's reply, or null when it has no words yet. */
export function previewText(turn: TurnView): string | null {
  const env = envelopeOf(turn.surface);
  const words = (env?.message.updateComponents?.components ?? []).flatMap((c) => textOf(c)).join(" ").trim();
  return words ? words.slice(0, 160) : null;
}

/** "0:07", "1:42", "12:05": the in-flight turn's elapsed time. */
export function formatElapsed(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** A turn as the validation view shows it (#378): what it said, without the runs and approvals it named. */
export function withoutRuns(turn: TurnView): TurnView {
  return { ...turn, run_ids: [], approval_ids: [] };
}
