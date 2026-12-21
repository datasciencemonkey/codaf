import { useEffect, useId, useState } from "react";
import type { AgentView } from "../api/types";
import { judgeLine, sandboxesLine } from "./agentSheetText";

/**
 * The Agent sheet's Advanced section (#269): what this install's runs depend on
 * (`AgentView.install`, #278), and sharing the built-in skills to Unity Catalog for other tools
 * (`POST /api/skills/publish-vendored`, #264). Neither is needed to use PartyFact.
 */

/** Sandboxes and the injection judge, as the view reads them. The "checked" time ticks. */
export function InstallReadout({ install }: { install: AgentView["install"] }) {
  const checkedAt = install?.sandboxes?.checked_at ?? null;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!checkedAt) return;
    const id = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, [checkedAt]);
  if (install == null) return <p className="fp-muted">This build has no install readout.</p>;
  const rows: Array<[string, string]> = [
    ["Sandboxes", sandboxesLine(install.sandboxes, now)],
    ["Injection judge", judgeLine(install.injection_judge)],
  ];
  return (
    <ul className="fp-install" aria-label="This install">
      {rows.map(([label, value]) => (
        <li key={label} className="fp-install-row">
          <span className="fp-install-label">{label}</span>
          <span className="fp-install-value">{value}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * "Share built-in skills to Unity Catalog (for other tools)": an optional copy of the pack into
 * the owner's skills schema. It needs the secure-code sign-in and a saved catalog; the reason
 * it can't be pressed sits under it, with the step that fixes it.
 */
export function ShareBuiltin({
  count,
  location,
  busy,
  error,
  onShare,
  onSignIn,
  onChooseLocation,
}: {
  count: number;
  location: AgentView["skills_location"];
  busy: boolean;
  error: string | null;
  onShare(): void;
  onSignIn?: () => void;
  onChooseLocation(): void;
}) {
  const reasonId = useId();
  const where = location.catalog && location.schema ? `${location.catalog}.${location.schema}` : null;
  const blocked = !location.can_write ? "sign_in" : where === null ? "location" : null;
  return (
    <div className="fp-share">
      <p className="fp-share-title">Share built-in skills to Unity Catalog (for other tools)</p>
      <p className="fp-muted">
        PartyFact doesn&apos;t need this: while Built-in skills is on, the agent in chat and runs read them from the app. Sharing copies
        all {count} into {where ? <span className="fp-data">{where}</span> : "your skills schema"} for other tools that read
        skills from Unity Catalog. It doesn&apos;t turn anything on or off.
      </p>
      <div className="fp-share-act">
        <button
          type="button"
          className="fp-share-btn"
          disabled={blocked !== null || busy}
          aria-busy={busy || undefined}
          aria-describedby={blocked ? reasonId : undefined}
          onClick={onShare}
        >
          Share to Unity Catalog
        </button>
        {blocked && (
          <p className="fp-share-why" id={reasonId}>
            {blocked === "sign_in" ? (location.blocked_reason ?? "Sign in with a code first.") : "Choose where skills are stored first."}{" "}
            {blocked === "location" ? (
              <button type="button" className="fp-text-btn" onClick={onChooseLocation}>
                Choose where
              </button>
            ) : (
              onSignIn && (
                <button type="button" className="fp-text-btn" onClick={onSignIn}>
                  Sign in
                </button>
              )
            )}
          </p>
        )}
      </div>
      {error && (
        <p className="fp-sheet-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
