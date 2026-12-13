export interface PreferenceItem {
  pref_id: string;
  scope: "factory" | "global";
  factory_id: string | null;
  pref_key: string;
  value_text: string;
  raw_signal: string;
  status: "quarantined" | "active" | "superseded";
  source_type: string;
}

interface Props {
  preferences: PreferenceItem[];
  onConfirm?: (prefId: string) => void;
  onPromoteGlobal?: (prefId: string) => void;
}

export function PreferencesPanel({ preferences, onConfirm, onPromoteGlobal }: Props) {
  return (
    <section aria-label="Preferences">
      <h2>Learned Preferences (Anti-Injection Quarantine)</h2>
      {preferences.length === 0 && <p>No preferences recorded yet.</p>}
      {preferences.map((pref) => (
        <article key={pref.pref_id} data-testid={`pref-${pref.status}`}>
          <div>
            <strong>{pref.pref_key}</strong> [{pref.scope} · {pref.status} · {pref.source_type}]
          </div>
          <div>
            <span>Verbatim injected text: </span>
            <code data-testid="pref-verbatim">{pref.value_text}</code>
          </div>
          <div>
            <span>Raw human signal: </span>
            <span data-testid="pref-raw-signal">{pref.raw_signal}</span>
          </div>
          {pref.status === "quarantined" && (
            <button type="button" onClick={() => onConfirm?.(pref.pref_id)}>
              Confirm &amp; Activate (WebAuthn)
            </button>
          )}
          {pref.status === "active" && pref.scope === "factory" && (
            <button type="button" onClick={() => onPromoteGlobal?.(pref.pref_id)}>
              Promote to Global (WebAuthn)
            </button>
          )}
        </article>
      ))}
    </section>
  );
}
