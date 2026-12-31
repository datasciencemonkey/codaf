import { useEffect, type ReactNode } from "react";
import { A2UISurface, type A2UIEnvelope } from "../a2ui/A2UISurface";
import type { ValidationView } from "../api/validations";
import { nameText, refusedWords, stageName } from "./words";

/** The open validation as a card of the chat's own catalog: its product, its stage, its one next step. */
function envelopeOf(product: string, stage: string, step: string): A2UIEnvelope {
  return {
    envelope_seq: 1,
    surface_id: "validation-step",
    message: {
      version: "1.0",
      updateComponents: {
        surfaceId: "validation-step",
        components: [{ id: "card", component: "Card", props: { title: product, subtitle: stage }, children: [{ id: "step", component: "Text", props: { text: step } }] }],
      },
    },
  };
}

/** What had the focus is gone, and nobody has gone on to something else: only then may the page move it. */
export const focusIsFree = () => !document.activeElement || document.activeElement === document.body || !document.activeElement.isConnected;

/** After a press on the card (#568): also when the focus is still on it. Somebody who types in the chat meanwhile stays there. */
export const mayMove = () => focusIsFree() || document.activeElement!.closest(".fp-val-card") !== null;

/** To the next step on the page, once the panel is out of its way. */
export function goToStep() {
  window.setTimeout(() => {
    const step = document.getElementById("val-next");
    step?.closest("section")?.scrollIntoView?.({ block: "start" });
    step?.focus({ preventScroll: true });
  }, 0);
}

/**
 * The chat's small card for the open validation (#379). It says where things stand and goes there;
 * the step itself is done on the page, so this never has a button of its own. The link is not part
 * of the A2UI card: the catalog opens only other sites, and this is a place in the app.
 */
export function StepCard({ product, stage, step, href }: { product: string; stage: string; step: string; href: string }) {
  return (
    <section className="fp-val-stepcard fp-turn-surface" aria-label={`Where ${product} stands`}>
      <A2UISurface envelope={envelopeOf(product, stage, step)} workspaceHost="" />
      <a className="fp-link" href={href} onClick={goToStep}>
        Go to this step
      </a>
    </section>
  );
}

/**
 * Puts the card in the chat for as long as `view` is on screen, and only when it says something new. `words`: of the page for its
 * step, when they are not the server's.
 * `href` is the page's own address with nothing open over it, whatever was open when the card was made.
 */
export function useStepCard(view: ValidationView | null, words: string | null, href: string, onCard: (card: ReactNode) => void) {
  const product = view ? nameText(view.product_name) : null;
  const stage = view ? stageName(view) : "";
  const step = view ? [words ?? view.next_step.text, refusedWords(view.next_step)].filter(Boolean).join(" ") : "";
  useEffect(() => {
    onCard(product === null ? null : <StepCard product={product} stage={stage} step={step} href={href} />);
  }, [product, stage, step, href, onCard]);
  useEffect(() => () => onCard(null), [onCard]);
}
