import { useEffect, useRef } from "react";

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

/**
 * Resolves true once the panel has the message: it is sent, or it sits in the panel with the
 * panel's own error and "Try again". False when the panel could not take it at all.
 */
export type AgentReceiver = (handoff: AgentHandoff) => Promise<boolean>;

let receiver: AgentReceiver | null = null;

/** The agent panel: receive the first-run composer's message while mounted. */
export function useAgentReceiver(receive: AgentReceiver): void {
  const latest = useRef(receive);
  latest.current = receive;
  useEffect(() => {
    const mine: AgentReceiver = (handoff) => latest.current(handoff);
    receiver = mine;
    return () => {
      if (receiver === mine) receiver = null;
    };
  }, []);
}

/** Hand the owner's message to the agent panel; false when none is mounted or it wasn't sent. */
export function handOffToAgent(handoff: AgentHandoff): Promise<boolean> {
  return receiver ? receiver(handoff) : Promise.resolve(false);
}

let opener: (() => (() => void) | null) | null = null;

/**
 * The agent panel: let Home's "Tell the agent what to validate" (#271) open it to the dock with
 * the composer focused, as ⌘J does. Pass null while the panel draws nothing (the first-run stage
 * owns the composer then).
 */
export function useAgentOpener(open: (() => void) | null): void {
  const latest = useRef(open);
  latest.current = open;
  useEffect(() => {
    const mine = () => latest.current;
    opener = mine;
    return () => {
      if (opener === mine) opener = null;
    };
  }, []);
}

/** Open the agent panel's composer; false when no panel can show one right now. */
export function openAgentComposer(): boolean {
  const open = opener?.() ?? null;
  open?.();
  return open !== null;
}
