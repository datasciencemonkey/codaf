import { useId, useState, type Ref } from "react";
import type { AgentView } from "../api/types";
import { AgentText } from "./ApprovalCard";

/**
 * "Where skills are stored" (spec §2.7, §6.8), behind a disclosure: the catalog PartyFact makes
 * the owner's schema in, prefilled with the workspace's default catalog until one is saved. Open and the field's ref are the parent's, so the built-in box's
 * "Choose where" can open it and put focus in the field.
 */
export function SkillsLocation({
  location,
  open,
  onOpen,
  busy,
  error,
  onSave,
  inputRef,
}: {
  location: AgentView["skills_location"];
  open: boolean;
  onOpen(open: boolean): void;
  busy: boolean;
  error: string | null;
  onSave(catalog: string): void;
  inputRef?: Ref<HTMLInputElement>;
}) {
  const fieldId = useId();
  const reasonId = useId();
  // Until the owner types, the field shows the saved catalog, else the workspace default
  // (`default_catalog`, #233), which may arrive on a later read (after signing in)
  const [typed, setTyped] = useState<string | null>(null);
  const draft = typed ?? location.catalog ?? location.default_catalog ?? "";
  const where = location.catalog && location.schema ? `${location.catalog}.${location.schema}` : null;

  const trimmed = draft.trim();
  return (
    <details
      className="fp-where"
      open={open}
      onToggle={(e) => {
        if (e.currentTarget.open !== open) onOpen(e.currentTarget.open);
      }}
    >
      <summary className="fp-where-head">
        <svg className="fp-chevron" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
          <path d="M3.5 2.5 6 5 3.5 7.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
        </svg>
        <span>Where skills are stored</span>
        <span className="fp-where-value">{where ?? "Not chosen yet"}</span>
      </summary>
      <form
        className="fp-where-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (trimmed) onSave(trimmed);
        }}
      >
        <p className="fp-muted">Pick a catalog. PartyFact makes a schema for you inside it.</p>
        <div className="fp-where-row">
          <label className="fp-visually-hidden" htmlFor={fieldId}>
            Catalog
          </label>
          <input
            ref={inputRef}
            id={fieldId}
            className="fp-add-input"
            value={draft}
            placeholder="main"
            spellCheck={false}
            autoComplete="off"
            disabled={!location.can_write}
            aria-describedby={location.can_write ? undefined : reasonId}
            onChange={(e) => setTyped(e.target.value)}
          />
          <button
            type="submit"
            className="fp-where-save"
            disabled={!location.can_write || busy || !trimmed || trimmed === location.catalog}
            aria-busy={busy || undefined}
          >
            Save
          </button>
        </div>
        {!location.can_write && (
          <p className="fp-muted" id={reasonId}>
            {location.blocked_reason ?? "Sign in with a code first."}
          </p>
        )}
        {where && (
          <p className="fp-muted">
            Changing it turns built-in skills off until you turn them on again. Skills you added stay in{" "}
            <span className="fp-data">{where}</span>.
          </p>
        )}
        {error && (
          <p className="fp-sheet-error" role="alert">
            <AgentText text={error} />
          </p>
        )}
      </form>
    </details>
  );
}
