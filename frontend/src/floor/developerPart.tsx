import { useState, useSyncExternalStore, type ReactNode } from "react";
import type { RunView } from "../api/types";
import type { PaletteCommand } from "../components/CommandPalette";
import type { AgentState } from "../state/useAgentView";
import type { LiveSlice, Session } from "../state/useSession";
import type { SheetContext, SheetSections } from "./AgentSheet";
import type { ConnectionsSummary } from "./connectionsText";
import type { FloorRouteState } from "./useFloorRoute";

/**
 * What the developer screens add to the shared shell (#394). `DeveloperView` holds all their state,
 * draws nothing itself, and puts this in the store after each render; the shell's pieces draw it in
 * their own places (`FromDeveloper`). So the shell imports no developer screen, and the agent panel
 * keeps its place in the tree, its conversation and its draft when the developer screens arrive.
 */
export interface DeveloperPart {
  /** What the developer view reads with every refresh. */
  slices: readonly LiveSlice[];
  /** The top bar's Connections control and Dev mode tag. */
  connections: ConnectionsSummary;
  devMode: boolean;
  /** Home, the Floor or the Archive: the page under the bar. */
  page: ReactNode;
  /** The Connections popover and the Guardrails sheet. */
  popover: ReactNode;
  sheet: ReactNode;
  /** The first-run stage owns the composer; or it may, on an install not read yet. */
  stageHasComposer: boolean;
  mayHoldPanel: boolean;
  turns: DeveloperTurns;
  agentSheet(sheet: SheetContext): SheetSections;
  commands(shared: { agent: PaletteCommand; view: PaletteCommand[]; theme: PaletteCommand }): PaletteCommand[];
}

/** What a conversation's turns can name in the developer view: runs, and decisions. */
export interface DeveloperTurns {
  /** The Floor's runs: the run chips' bay numbers and the Full panel's rail. */
  runs: RunView[];
  /** The native card, or the receipt, for a decision a turn raised (D6: never A2UI). */
  renderApproval(id: string, on: { decided(): void; openRun(runId: string): void }): ReactNode;
}

/** Before the developer screens have loaded, a turn's runs and decisions are not known yet. */
export const NO_TURNS_YET: DeveloperTurns = { runs: [], renderApproval: () => null };

export interface DeveloperViewProps {
  session: Session;
  agent: AgentState;
  route: FloorRouteState;
  /** False while the validation view is up: it keeps its state, asks for nothing and times nothing. */
  onScreen: boolean;
  onAskAgent(): void;
  store: DeveloperStore;
}

export interface DeveloperStore {
  get(): DeveloperPart | null;
  set(part: DeveloperPart | null): void;
  subscribe(onChange: () => void): () => void;
}

export function useDeveloperStore(): DeveloperStore {
  const [store] = useState<DeveloperStore>(() => {
    let part: DeveloperPart | null = null;
    const listeners = new Set<() => void>();
    return {
      get: () => part,
      set: (next) => {
        part = next;
        for (const tell of [...listeners]) tell();
      },
      subscribe: (tell) => {
        listeners.add(tell);
        return () => void listeners.delete(tell);
      },
    };
  });
  return store;
}

/** Draws a piece of the shell with what the developer screens add; null until they have loaded. */
export function FromDeveloper({ store, children }: { store: DeveloperStore; children(part: DeveloperPart | null): ReactNode }) {
  return <>{children(useSyncExternalStore(store.subscribe, store.get))}</>;
}
