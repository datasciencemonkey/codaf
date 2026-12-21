import { useId, useState } from "react";
import type { RunView } from "../api/types";
import { EventDisplaySvg } from "../home/eventDisplay/EventDisplaySvg";
import { EMPTY_EVENT } from "../home/eventDisplay/model";
// The detector's .pf-det-* rules, as the workstation's live event display imports them (#169)
import "../home/home.css";
import { bayNumber } from "./floorModel";
import { LAYERS, LAYERS_LEDE, LAYERS_TITLE, LIMITS, LIMITS_TITLE, runAtLayer } from "./guardrailsText";
import "./guardrails.styles.css";

/**
 * The Guardrails sheet (Floorplan spec §2.2, S6 #224): Home's five layers, inside out, and what
 * they do not catch, opened from a run's guardrail counts (`#floor/guardrails/<run_id>`), from
 * the first-run detector and from ⌘K. Opened for a run, each layer that caught something says
 * so beside its text. The little detector is the same drawing: the ring of the layer under the
 * pointer goes to ink (decoration only; the list says everything in words).
 */
export function GuardrailsSheet({ run }: { run: RunView | null }) {
  const titleId = useId();
  const limitsId = useId();
  const [ring, setRing] = useState<number | null>(null);
  return (
    <div className="fp-guard">
      {run && <p className="fp-guard-run fp-data">{`Run ${bayNumber(run.seq)} · ${run.repo}`}</p>}
      <div className="fp-guard-head">
        {/* `.pf-tokens` lends the detector its --pf-* colours until S9 moves them to :root */}
        <div className="fp-guard-fig pf-tokens" data-ring={ring ?? undefined} aria-hidden="true">
          <EventDisplaySvg model={EMPTY_EVENT} />
        </div>
        <div>
          <h3 className="fp-guard-title" id={titleId}>
            {LAYERS_TITLE}
          </h3>
          <p className="fp-guard-lede">{LAYERS_LEDE}</p>
        </div>
      </div>
      <ol className="fp-guard-layers" aria-labelledby={titleId} onPointerLeave={() => setRing(null)}>
        {LAYERS.map((layer) => {
          const caught = run ? runAtLayer(run.guardrails, layer.ring) : null;
          return (
            <li className="fp-guard-layer" key={layer.ring} onPointerEnter={() => setRing(layer.ring)}>
              <span className="fp-guard-n" aria-hidden="true">
                {layer.ring}
              </span>
              <div>
                <h4 className="fp-guard-h">{layer.heading}</h4>
                <p className="fp-guard-text">{layer.text}</p>
                {layer.example && <p className="fp-guard-ev">{layer.example}</p>}
                {caught && <p className="fp-guard-caught">{caught}</p>}
              </div>
            </li>
          );
        })}
      </ol>
      <section className="fp-guard-limits" aria-labelledby={limitsId}>
        <h3 className="fp-guard-title" id={limitsId}>
          {LIMITS_TITLE}
        </h3>
        <ul>
          {LIMITS.map((limit) => (
            <li key={limit}>{limit}</li>
          ))}
        </ul>
      </section>
    </div>
  );
}
