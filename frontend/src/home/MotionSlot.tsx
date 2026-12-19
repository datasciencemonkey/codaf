import { cloneElement, type ReactElement } from "react";

/**
 * Rive slots (design spec §10). Every animation on Home and Launch ships in code; these three
 * places are built so a `.riv` file could replace the coded version later without a redesign.
 *
 * The Rive path is not wired (open item O-5: the runtime is WebAssembly, which the app's
 * `script-src 'self'` CSP blocks, and the Marketplace rules forbid prebuilt binaries). So a
 * `MotionSlot` renders its required coded fallback, marked `data-motion-slot`, and nothing else:
 * no wrapper element, no runtime, no network request.
 *
 * The contract below is what a designer builds against: state machine `main` with these inputs.
 * Art rules: only the §4.1 token colours, 1–2px lines, no gradients or glow, no characters, and
 * a still first frame that matches the coded fallback.
 */
export interface MotionSlotInputs {
  /** The collision button on Home, Launch and the close section. */
  vertex: {
    hover: boolean;
    /** The field has text. */
    armed: boolean;
    /** Trigger: the press. */
    fire: true;
    /** 0 dark, 1 light. */
    theme: 0 | 1;
  };
  /** The Launch step-1 circle. */
  "signin-seal": {
    /** 0 signed out, 1 code issued, 2 signed in, 3 expired. */
    state: 0 | 1 | 2 | 3;
    /** Trigger: a wrong code or a failed step. */
    error: true;
  };
  /** The five step numbers in "How a run goes". */
  "run-record": {
    /** Trigger. */
    play: true;
    theme: 0 | 1;
  };
}

export type MotionSlotName = keyof MotionSlotInputs;

export const MOTION_SLOTS: Record<MotionSlotName, { where: string; artboard: string }> = {
  vertex: { where: "The vertex button", artboard: "152×152, transparent, button centred" },
  "signin-seal": { where: "Launch step 1's circle", artboard: "68×68, transparent" },
  "run-record": {
    where: "How a run goes, step numbers",
    artboard: "5 artboards, 96×96 each, named step-01 … step-05",
  },
};

export interface MotionSlotProps<N extends MotionSlotName> {
  name: N;
  /** The state a Rive file would be driven by. Unused while the slot shows its fallback. */
  inputs?: Partial<MotionSlotInputs[N]>;
  /** The coded fallback: one element, which the slot renders as it is. */
  children: ReactElement<Record<string, unknown>>;
}

export function MotionSlot<N extends MotionSlotName>({ name, children }: MotionSlotProps<N>) {
  return cloneElement(children, { "data-motion-slot": name });
}
