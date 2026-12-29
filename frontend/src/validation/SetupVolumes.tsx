import { useId, useState } from "react";
import { useApi } from "../api/context";
import { Copy, Go, Outcome } from "./parts";
import { usePage } from "./page";
import { useUnsaved } from "./unsaved";
import { useDoing } from "./useValidation";
import { createStatements, DEFAULT_NAMES, nameProblem, namesOf, namesReady, volumePaths, type VolumeNames } from "./volumes";

/**
 * The two volumes, once per install (#379): two names to type, the exact statements to run, and
 * one button. Nothing is written until the owner has run them.
 */
export function SetupVolumes({ primary, onDone }: { primary: boolean; onDone?(): void }) {
  const { validations } = useApi();
  const { settings, onSettings } = usePage();
  const { busy, error, run } = useDoing();
  const [names, setNames] = useState<VolumeNames>(
    () => namesOf(settings?.private_volume ?? null, settings?.outbox_volume ?? null) ?? DEFAULT_NAMES
  );
  const { touch, clear } = useUnsaved();
  const [more, setMore] = useState(false);
  const id = useId();
  const set = (key: keyof VolumeNames) => (value: string) => {
    touch();
    setNames((n) => ({ ...n, [key]: value.trim() }));
  };
  const statements = createStatements(names);
  const ready = namesReady(names);

  if (settings?.set_by_deploy.length === 2) {
    return <p className="fp-val-note">Whoever deployed this app chose where files are kept. Ask them to change it.</p>;
  }
  const field = (key: keyof VolumeNames, label: string, hint: string) => {
    const wrong = nameProblem(names[key]);
    return (
      <div className="fp-val-field">
        <label htmlFor={`${id}-${key}`}>{label}</label>
        <input id={`${id}-${key}`} className="fp-val-input fp-val-mono" value={names[key]} placeholder={hint} autoComplete="off" autoCapitalize="none" spellCheck={false}
          aria-invalid={wrong !== null} aria-describedby={wrong ? `${id}-${key}-wrong` : undefined} onChange={(e) => set(key)(e.target.value)} />
        {wrong && <p className="fp-val-error" id={`${id}-${key}-wrong`}>{wrong}</p>}
      </div>
    );
  };

  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        void run(async () => {
          onSettings(await validations.putSettings({ ...volumePaths(names), warehouse_id: settings?.warehouse_id ?? null }));
          clear();
          onDone?.();
        });
      }}
    >
      <p className="fp-val-lede">
        First, and only once: make two volumes in your own workspace. Your uploads stay in the first. Only a package you approve goes to
        the second. Each has to be new or empty, or the one you used for the same thing before.
      </p>
      <div className="fp-val-pair">
        {field("catalog", "A catalog you can use", "main")}
        {field("schema", "A schema in it", "default")}
      </div>
      {more ? (
        <div className="fp-val-pair">
          {field("uploads", "Volume for your uploads", DEFAULT_NAMES.uploads)}
          {field("outbox", "Volume for approved packages", DEFAULT_NAMES.outbox)}
        </div>
      ) : (
        <button type="button" className="fp-text-btn fp-val-start" onClick={() => setMore(true)}>
          Use other volume names
        </button>
      )}
      <div className="fp-val-code">
        <div className="fp-val-row">
          <p className="fp-val-code-title">Run this in a SQL editor in your workspace</p>
          <Copy text={statements} label="Copy the SQL" />
        </div>
        <pre tabIndex={0} aria-label="The SQL to run">{statements}</pre>
      </div>
      <div className="fp-val-row fp-val-actions">
        <Go primary={primary} busy={busy} busyLabel="Saving" disabled={!ready}>
          I ran it, use these
        </Go>
        {!ready && <p className="fp-val-note">Fill in the catalog and the schema first.</p>}
      </div>
      <Outcome error={error} />
    </form>
  );
}
