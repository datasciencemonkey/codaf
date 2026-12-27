import { useId, useState } from "react";
import { useApi } from "../api/context";
import type { PartnerType } from "../api/validations";
import { TypeOptions } from "./PartnerType";
import { Go, Outcome } from "./parts";
import { useDoing } from "./useValidation";
import { isPartnerType } from "./words";

/** Start one, `#validations/new` (#379): two names, and the type if the partner knows it. */
export function NewValidation({ draft, listHref, onCreated }: { draft?: { product?: string; type?: string }; listHref: string; onCreated(id: string): void }) {
  const { validations } = useApi();
  const [partner, setPartner] = useState("");
  const [product, setProduct] = useState(draft?.product ?? "");
  const [type, setType] = useState<PartnerType | null>(isPartnerType(draft?.type) ? draft.type : null);
  const { busy, error, run } = useDoing();
  const id = useId();
  const ready = partner.trim() !== "" && product.trim() !== "";
  return (
    <main className="fp-val-page" aria-labelledby="val-new" data-testid="validation-new">
      <div className="fp-val-col">
        <a className="fp-val-back" href={listHref}>
          <svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false"><path d="M6.5 2 3.5 5l3 3" fill="none" stroke="currentColor" strokeWidth="1.25" /></svg>
          All validations
        </a>
        <header className="fp-val-top">
          <h2 className="fp-val-name-big" id="val-new">What are we validating?</h2>
        </header>
        <form
          className="fp-val-desk fp-val-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (!ready) return;
            void run(async () => {
              const made = await validations.create({ partner_name: partner.trim(), product_name: product.trim() });
              // Made either way: if the type is refused, its page asks for it again
              if (type) await validations.setTrack(made.validation_id, type).catch(() => {});
              onCreated(made.validation_id);
            });
          }}
        >
          <div className="fp-val-pair">
            <div className="fp-val-field">
              <label htmlFor={`${id}-partner`}>Your company</label>
              <input id={`${id}-partner`} className="fp-val-input" value={partner} maxLength={80} autoComplete="organization" onChange={(e) => setPartner(e.target.value)} />
            </div>
            <div className="fp-val-field">
              <label htmlFor={`${id}-product`}>Your product</label>
              <input id={`${id}-product`} className="fp-val-input" value={product} maxLength={120} autoComplete="off" onChange={(e) => setProduct(e.target.value)} />
            </div>
          </div>
          <fieldset className="fp-val-fieldset">
            <legend>How does it work with Databricks?</legend>
            <TypeOptions name="new-type" value={type} onChange={setType} unsure="We suggest one once we have seen your demo." />
          </fieldset>
          <div className="fp-val-row fp-val-actions">
            <Go primary busy={busy} busyLabel="Starting" disabled={!ready}>Start the validation</Go>
            {!ready && <p className="fp-val-note">Fill in your company and your product first.</p>}
          </div>
          <Outcome error={error} />
        </form>
      </div>
    </main>
  );
}
