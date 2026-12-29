import { useEffect, useRef, useState } from "react";
import type { PartnerType } from "../api/validations";
import { usePage } from "./page";
import { Go, Outcome, Panel, Said } from "./parts";
import { useDoing, useDraft } from "./useValidation";
import { isPartnerType, PARTNER_TYPES, typeName } from "./words";

export function TypeOptions({ name, value, unsure, onChange }: { name: string; value: PartnerType | null; unsure?: string; onChange(value: PartnerType | null): void }) {
  const options = [...PARTNER_TYPES, ...(unsure ? [{ id: null, name: "Not sure yet", what: unsure }] : [])];
  return (
    <div className="fp-val-types">
      {options.map((t) => (
        <label className="fp-val-type" key={t.id ?? "unsure"}>
          <input type="radio" name={name} checked={value === t.id} onChange={() => onChange(t.id)} />
          <span className="fp-val-type-name">{t.name}</span>
          <span className="fp-val-type-what">{t.what}</span>
        </label>
      ))}
    </div>
  );
}

/** Confirm the partner type. The app may suggest one from the demo; only the partner sets it. */
export function PartnerTypeForm({ primary, startHere = false, onDone }: { primary: boolean; startHere?: boolean; onDone?(): void }) {
  const { id: validation, view, write } = usePage();
  const form = useRef<HTMLFormElement>(null);
  // The button that opened it is gone: the keyboard goes on in the form
  useEffect(() => {
    if (startHere) form.current?.querySelector<HTMLInputElement>("input:checked, input")?.focus();
  }, [startHere]);
  const [first] = useState(view.track ?? view.proposed_track);
  const [picked, setPicked, saved] = useDraft(`${validation}:type`, "", false);
  const pick = isPartnerType(picked) ? picked : first;
  const { busy, error, run } = useDoing();
  return (
    <form
      ref={form}
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (pick) void run(() => write((api, id) => api.setTrack(id, pick))).then((ok) => {
          if (!ok) return;
          saved();
          onDone?.();
        });
      }}
    >
      {!view.track && view.proposed_track && (
        <div className="fp-val-suggest">
          <p className="fp-val-lede">From your demo, this looks like: {typeName(view.proposed_track)}.</p>
          {view.proposed_track_reason && <Said by="agent">{view.proposed_track_reason}</Said>}
        </div>
      )}
      <fieldset className="fp-val-fieldset">
        <legend className="fp-visually-hidden">Partner type</legend>
        <TypeOptions name="partner-type" value={pick} onChange={(type) => setPicked(type ?? "")} />
      </fieldset>
      {view.track && pick !== view.track && (
        <p className="fp-val-note" data-tone="warn">
          Another type has another checklist. Your files stay, and everything is checked again.
        </p>
      )}
      <div className="fp-val-row fp-val-actions">
        <Go primary={primary} busy={busy} busyLabel="Saving" disabled={!pick || pick === view.track}>
          {pick ? `Confirm ${typeName(pick)}` : "Choose one"}
        </Go>
        {onDone && <button type="button" className="fp-text-btn" onClick={() => { saved(); onDone(); }}>Cancel</button>}
      </div>
      <Outcome error={error} />
    </form>
  );
}

export function PartnerTypePanel() {
  const { view, editable } = usePage();
  const [editing, setEditing] = useState(false);
  if (!view.track) return null;
  return (
    <Panel title="Partner type" action={editable && !editing && <button type="button" className="fp-val-quiet" onClick={() => setEditing(true)}>Change it</button>}>
      {editing ? <PartnerTypeForm primary={false} onDone={() => setEditing(false)} /> : <p className="fp-val-lede">{typeName(view.track)}</p>}
    </Panel>
  );
}
