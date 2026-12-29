import type { PartnerType } from "../api/validations";
import { PARTNER_TYPES } from "./words";

export function TypeOptions({ name, value, onChange }: { name: string; value: PartnerType | null; onChange(value: PartnerType): void }) {
  return (
    <div className="fp-val-types">
      {PARTNER_TYPES.map((t) => (
        <label className="fp-val-type" key={t.id}>
          <input type="radio" name={name} checked={value === t.id} onChange={() => onChange(t.id)} />
          <span className="fp-val-type-name">{t.name}</span>
          <span className="fp-val-type-what">{t.what}</span>
        </label>
      ))}
    </div>
  );
}
