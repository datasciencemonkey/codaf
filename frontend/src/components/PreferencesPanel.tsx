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
    <section className="codaf-section" aria-label="Preferences">
      <div className="codaf-section-head">
        <h2>Learned Preferences</h2>
      </div>
      {preferences.length === 0 && (
        <p>No preferences recorded yet. Confirmed choices propagate across coding and Genie turns.</p>
      )}
      {preferences.map((pref) => (
        <article key={pref.pref_id} className="codaf-item" data-testid={`pref-${pref.status}`}>
          <div className="codaf-item-row">
            <div>
              <strong>{pref.pref_key}</strong>{" "}
              <span className={pref.status === "active" ? "codaf-pill is-ok" : "codaf-pill is-warn"}>
                [{pref.scope} {pref.status} {pref.source_type}]
              </span>
            </div>
            <div className="codaf-input-row">
              {pref.status === "quarantined" && (
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => onConfirm?.(pref.pref_id)}
                >
                  Confirm &amp; Activate (WebAuthn)
                </button>
              )}
              {pref.status === "active" && pref.scope === "factory" && (
                <button type="button" onClick={() => onPromoteGlobal?.(pref.pref_id)}>
                  Promote to Global (WebAuthn)
                </button>
              )}
            </div>
          </div>
          <div className="codaf-pref-grid">
            <div className="codaf-pref-box">
              <span className="codaf-pref-label">Verbatim injected text</span>
              <code data-testid="pref-verbatim">{pref.value_text}</code>
            </div>
            <div className="codaf-pref-box">
              <span className="codaf-pref-label">Raw human signal</span>
              <span data-testid="pref-raw-signal">{pref.raw_signal}</span>
            </div>
          </div>
        </article>
      ))}
    </section>
  );
}
