import { formatRenewsUntil } from "../auth/SecureCodeSignIn";
import type { ConnectionsState } from "../state/useConnections";
import { connectionsSummary } from "./connectionsText";

/**
 * The Connections popover, S0: both sign-ins side by side, in words (spec §2.6, §6.5). The
 * device-code steps (`DeviceCodeCard`) arrive in S3; until then the workstation signs in.
 */
export function ConnectionsPopover({
  connections,
  owner,
  now,
}: {
  connections: ConnectionsState;
  owner: string;
  now: Date;
}) {
  const summary = connectionsSummary(connections);
  const renews = connections.secureCode?.renewsUntil;
  const databricksLine = {
    on: renews ? `Runs keep going until ${formatRenewsUntil(renews, now)}.` : "Runs keep going for 24 hours.",
    off: "Sign in with a code so runs keep going for 24 hours.",
    expired: "Your background sign-in ended. Sign in again to keep runs going.",
    unknown: "Checking the background sign-in…",
  }[summary.databricks];
  const githubLine = {
    connected: `Connected as ${connections.githubLogin}.`,
    disconnected: "Needed so runs can open pull requests.",
    not_set_up: "GitHub sign-in isn't set up on this install.",
  }[summary.github];

  return (
    <div className="fp-conn-grid">
      <section className="fp-conn-col" data-provider="databricks" aria-labelledby="floor-conn-databricks">
        <h3 className="fp-label" id="floor-conn-databricks">
          Databricks
        </h3>
        <p className="fp-conn-status" data-state={summary.databricks}>
          <span className="fp-conn-dot" data-for="databricks" aria-hidden="true" />
          <span>
            Signed in as <span className="fp-data">{owner}</span>
          </span>
        </p>
        <p className="fp-muted">{databricksLine}</p>
      </section>
      <section className="fp-conn-col" data-provider="github" aria-labelledby="floor-conn-github">
        <h3 className="fp-label" id="floor-conn-github">
          GitHub
        </h3>
        <p className="fp-conn-status" data-state={summary.github}>
          <span className="fp-conn-dot" data-for="github" aria-hidden="true" />
          <span>{summary.github === "connected" ? "Connected" : "Not connected"}</span>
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
