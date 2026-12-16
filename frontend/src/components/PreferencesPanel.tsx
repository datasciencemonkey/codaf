import { useState } from "react";
import { CheckIcon, CloseIcon } from "./Icons";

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

export interface NewPreferenceInput {
  factory_id: string;
  pref_key: string;
  value_text: string;
  raw_signal: string;
}

const STATUS_BADGES: Record<PreferenceItem["status"], { label: string; className: string }> = {
  quarantined: { label: "Pending review", className: "codaf-pill is-warn" },
  active: { label: "Active", className: "codaf-pill is-ok" },
  superseded: { label: "Superseded", className: "codaf-pill" },
};

const SOURCE_LABELS: Record<string, string> = {
  human_prefer: "From your chat",
  auto_distilled: "Learned automatically",
  owner_turn_distilled: "Learned automatically",
  review: "From PR review",
  pr_review: "From PR review",
  llm_suggested: "Suggested in chat",
};

function scopeLabel(pref: PreferenceItem): string {
  if (pref.scope === "global") return "Global";
  return pref.factory_id ? `Factory: ${pref.factory_id}` : "Factory";
}

/** Plain-English origin of a preference; unknown sources read as words, not snake_case. */
function sourceLabel(sourceType: string): string {
  const known = SOURCE_LABELS[sourceType];
  if (known) return known;
  const words = sourceType.replace(/[_-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Unknown source";
}

interface CardProps {
  pref: PreferenceItem;
  /** " (Touch ID)" when the action runs a real passkey step-up, else "" */
  stepUp: string;
  onConfirm?: (prefId: string) => void;
  onPromoteGlobal?: (prefId: string) => void;
  onDelete?: (prefId: string) => void;
}

function PreferenceCard({ pref, stepUp, onConfirm, onPromoteGlobal, onDelete }: CardProps) {
  const status = STATUS_BADGES[pref.status] ?? STATUS_BADGES.superseded;
  const scope = scopeLabel(pref);
  return (
    <article className="codaf-item" data-testid={`pref-${pref.status}`} data-pref-id={pref.pref_id}>
      <div className="codaf-item-row">
        <div className="codaf-item-title-group codaf-pref-head">
          <strong className="codaf-pref-key">{pref.pref_key}</strong>
          <div className="codaf-pref-badges">
            <span className={status.className} data-testid="pref-status">
              {status.label}
            </span>
            <span className="codaf-pill" data-testid="pref-scope" title={scope}>
              {scope}
            </span>
            <span className="codaf-pill" data-testid="pref-source">
              {sourceLabel(pref.source_type)}
            </span>
          </div>
        </div>
        <div className="codaf-input-row">
          {pref.status === "quarantined" && (
            <button
              type="button"
              className="btn-primary"
              onClick={() => onConfirm?.(pref.pref_id)}
            >
              <CheckIcon size={14} />
              <span>Confirm &amp; Activate{stepUp}</span>
            </button>
          )}
          {pref.status === "active" && pref.scope === "factory" && (
            <button type="button" onClick={() => onPromoteGlobal?.(pref.pref_id)}>
              Promote to Global{stepUp}
            </button>
          )}
          {onDelete && (
            <button
              type="button"
              className="btn-danger-ghost"
              onClick={() => onDelete(pref.pref_id)}
            >
              <CloseIcon size={13} />
              <span>{pref.status === "quarantined" ? "Reject" : "Delete"}</span>
            </button>
          )}
        </div>
      </div>
      <div className="codaf-pref-grid">
        <div className="codaf-pref-box">
          <span className="codaf-pref-label">Verbatim injected text</span>
          <code className="codaf-pref-value" data-testid="pref-verbatim">
            {pref.value_text}
          </code>
        </div>
        <div className="codaf-pref-box">
          <span className="codaf-pref-label">Raw human signal</span>
          <span className="codaf-pref-signal" data-testid="pref-raw-signal">
            {pref.raw_signal}
          </span>
        </div>
      </div>
    </article>
  );
}

interface Props {
  preferences: PreferenceItem[];
  factoryIds?: string[];
  onConfirm?: (prefId: string) => void;
  onPromoteGlobal?: (prefId: string) => void;
  onDelete?: (prefId: string) => void;
  onSuggest?: (input: NewPreferenceInput) => void;
  /** True only when a real passkey step-up will run (webauthnActive && !devMode) */
  showTouchIdBadge?: boolean;
}

export function PreferencesPanel({
  preferences,
  factoryIds = [],
  onConfirm,
  onPromoteGlobal,
  onDelete,
  onSuggest,
  showTouchIdBadge = false,
}: Props) {
  const stepUp = showTouchIdBadge ? " (Touch ID)" : "";
  const [showForm, setShowForm] = useState(false);
  const [factoryId, setFactoryId] = useState(factoryIds[0] ?? "");
  const [prefKey, setPrefKey] = useState("");
  const [valueText, setValueText] = useState("");
  const [rawSignal, setRawSignal] = useState("");

  const quarantined = preferences.filter((p) => p.status === "quarantined");
  const activeGlobal = preferences.filter((p) => p.status === "active" && p.scope === "global");
  const activeFactory = preferences.filter((p) => p.status === "active" && p.scope === "factory");
  const others = preferences.filter((p) => p.status === "superseded");

  const renderCard = (pref: PreferenceItem) => (
    <PreferenceCard
      key={pref.pref_id}
      pref={pref}
      stepUp={stepUp}
      onConfirm={onConfirm}
      onPromoteGlobal={onPromoteGlobal}
      onDelete={onDelete}
    />
  );

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const fid = (factoryId || factoryIds[0] || "default").trim();
    if (!fid || !prefKey.trim() || !valueText.trim() || !rawSignal.trim()) return;
    onSuggest?.({
      factory_id: fid,
      pref_key: prefKey.trim(),
      value_text: valueText.trim().slice(0, 200),
      raw_signal: rawSignal.trim(),
    });
    setPrefKey("");
    setValueText("");
    setRawSignal("");
    setShowForm(false);
  };

  return (
    <section className="codaf-section" aria-label="Preferences">
      <div className="codaf-section-head">
        <h2>Learned Preferences ({preferences.length})</h2>
        {onSuggest && (
          <button
            type="button"
            className={showForm ? "" : "btn-primary"}
            onClick={() => setShowForm((v) => !v)}
          >
            {showForm ? "Cancel" : "Add Preference"}
          </button>
        )}
      </div>

      {showForm && (
        <form className="codaf-item codaf-form-grid" onSubmit={handleSubmit}>
          <strong>Suggest quarantined factory preference</strong>
          <div className="codaf-input-row">
            <input
              aria-label="Preference Factory ID"
              placeholder="Factory ID"
              value={factoryId || factoryIds[0] || ""}
              onChange={(e) => setFactoryId(e.target.value)}
              required
            />
            <input
              aria-label="Preference Key"
              placeholder="Key (e.g. testing, style)"
              value={prefKey}
              onChange={(e) => setPrefKey(e.target.value)}
              required
            />
          </div>
          <div className="codaf-input-row">
            <input
              aria-label="Preference Value"
              placeholder="Verbatim prompt rule (max 200 chars)"
              maxLength={200}
              value={valueText}
              onChange={(e) => setValueText(e.target.value)}
              required
            />
            <span className="codaf-muted codaf-tabular">{valueText.length}/200</span>
          </div>
          <div className="codaf-input-row">
            <input
              aria-label="Raw Human Signal"
              placeholder="Original reason / human signal..."
              value={rawSignal}
              onChange={(e) => setRawSignal(e.target.value)}
              required
            />
            <button type="submit" className="btn-primary">
              Save to Quarantine
            </button>
          </div>
        </form>
      )}

      {preferences.length === 0 ? (
        <div className="codaf-empty">
          <strong>No preferences recorded yet</strong>
          <p>
            Confirmed owner preferences start quarantined at factory scope, show verbatim injected
            text before activation, and propagate across coding and Genie turns (800-token cap).
          </p>
        </div>
      ) : (
        <>
          {quarantined.length > 0 && (
            <div className="codaf-group">
              <h3 className="codaf-group-title">
                Quarantined — Awaiting Review ({quarantined.length})
              </h3>
              {quarantined.map(renderCard)}
            </div>
          )}
          {activeGlobal.length > 0 && (
            <div className="codaf-group">
              <h3 className="codaf-group-title">Active — Global ({activeGlobal.length})</h3>
              {activeGlobal.map(renderCard)}
            </div>
          )}
          {activeFactory.length > 0 && (
            <div className="codaf-group">
              <h3 className="codaf-group-title">Active — Factory ({activeFactory.length})</h3>
              {activeFactory.map(renderCard)}
            </div>
          )}
          {others.length > 0 && (
            <div className="codaf-group">
              <h3 className="codaf-group-title">Superseded ({others.length})</h3>
              {others.map(renderCard)}
            </div>
          )}
        </>
      )}
    </section>
  );
}
