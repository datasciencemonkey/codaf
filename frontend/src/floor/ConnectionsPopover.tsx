import { formatRenewsUntil } from "../auth/SecureCodeSignIn";
import type { ConnectionsView } from "../api/types";
import { connectionsSummary } from "./connectionsText";

/**
 * The Connections popover, S0: both sign-ins side by side, in words (spec §2.6, §6.5), from
 * `ConnectionsView`. The device-code steps (`DeviceCodeCard`) arrive in S3; until then the
 * workstation signs in.
 */
export function ConnectionsPopover({ view, now }: { view: ConnectionsView | null; now: Date }) {
  if (!view) return <p className="fp-muted">Checking your sign-ins…</p>;
  const summary = connectionsSummary(view);
  const bg = view.databricks.background;
  const expires = bg.expires_at ? Math.floor(Date.parse(bg.expires_at) / 1000) : null;
  const backgroundLine = {
    on: expires ? `Runs keep going until ${formatRenewsUntil(expires, now)}.` : "Runs keep going for 24 hours.",
    pending: "Finish the sign-in with your code to keep runs going.",
    off: "Sign in with a code so runs keep going for 24 hours.",
    expired: "Your background sign-in ended. Sign in again to keep runs going.",
    unavailable: bg.unavailable_reason ?? "Background sign-in isn't available on this install.",
  }[bg.state];
  const githubLine = {
    connected: `Connected as ${view.github.login ?? "your GitHub account"}.`,
    pending: "Finish connecting on GitHub.",
    disconnected: "Needed so runs can open pull requests.",
    not_set_up: "GitHub sign-in isn't set up on this install.",
  }[view.github.state];

  return (
    <div className="fp-conn-grid">
      <section className="fp-conn-col" aria-labelledby="floor-conn-databricks">
        <h3 className="fp-label" id="floor-conn-databricks">
          Databricks
        </h3>
        {/* The workspace session is always on here: the Apps proxy signed the owner in */}
        <p className="fp-conn-status" data-state="on">
          <span className="fp-conn-dot" aria-hidden="true" />
          <span>
            Signed in as <span className="fp-data">{view.owner.user_name}</span>
          </span>
        </p>
        <p className="fp-conn-status fp-conn-sub" data-state={summary.databricks}>
          <span className="fp-conn-dot" aria-hidden="true" />
          <span>{backgroundLine}</span>
        </p>
        {view.missing_tools.length > 0 && (
          <p className="fp-muted">
            This install is missing {view.missing_tools.join(", ")}. Ask whoever installed PartyFact.
          </p>
        )}
      </section>
      <section className="fp-conn-col" aria-labelledby="floor-conn-github">
        <h3 className="fp-label" id="floor-conn-github">
          GitHub
        </h3>
        <p className="fp-conn-status" data-state={summary.github}>
          <span className="fp-conn-dot" aria-hidden="true" />
          <span>{view.github.state === "connected" ? "Connected" : "Not connected"}</span>
        </p>
        <p className="fp-muted">{githubLine}</p>
      </section>
      <p className="fp-conn-foot">
        <a className="fp-link" href="#settings">
          Sign in from the workstation
        </a>
      </p>
    </div>
  );
}
