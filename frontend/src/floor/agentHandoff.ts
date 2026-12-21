import { useEffect, useRef, useSyncExternalStore } from "react";

/**
 * The one seam between the first-run composer (S6, #224) and the agent panel (S2, #210), which
 * owns the owner's conversation and its send (spec §2.9, §4.2 #1).
 *
 * - The panel registers its send with `useAgentReceiver` while it is mounted.
 * - FirstRun's centre composer calls `handOffToAgent` with the owner's first message and where
 *   the composer was on screen (`from`), so the panel can open to the dock, fly its own composer
 *   in from that rect, and send the text through its one conversation.
 *
 * Nothing else crosses: no conversation state, no second send path while a panel is mounted.
 */
export interface AgentHandoff {
  text: string;
  /** The first-run composer's box on screen, for the hand-off's FLIP; null when unknown. */
  from: DOMRect | null;
}

/** Resolves true once the message is sent (the backend accepted the turn). */
export type AgentReceiver = (handoff: AgentHandoff) => Promise<boolean>;

let receiver: AgentReceiver | null = null;
const listeners = new Set<() => void>();

function setReceiver(next: AgentReceiver | null) {
  receiver = next;
  for (const listener of listeners) listener();
}

/** The agent panel: receive the first-run composer's message while mounted. */
export function useAgentReceiver(receive: AgentReceiver | null): void {
  const latest = useRef(receive);
  latest.current = receive;
  const enabled = receive !== null;
  useEffect(() => {
    if (!enabled) return;
    const mine: AgentReceiver = (handoff) => latest.current?.(handoff) ?? Promise.resolve(false);
    setReceiver(mine);
    return () => {
      if (receiver === mine) setReceiver(null);
    };
  }, [enabled]);
}

function subscribe(onChange: () => void) {
  listeners.add(onChange);
  return () => listeners.delete(onChange);
}

/** Whether an agent panel is mounted to take the hand-off. */
export function useAgentReceiverPresent(): boolean {
  return useSyncExternalStore(subscribe, () => receiver !== null, () => false);
}

/** Hand the owner's message to the agent panel; false when none is mounted or it wasn't sent. */
export function handOffToAgent(handoff: AgentHandoff): Promise<boolean> {
  return receiver ? receiver(handoff) : Promise.resolve(false);
}
