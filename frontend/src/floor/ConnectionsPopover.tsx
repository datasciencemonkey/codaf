import { useEffect, useRef, type ReactNode } from "react";
import type { ConnectionsView } from "../api/types";
import type { ConnectionFlows, DatabricksSide, GitHubSide } from "../state/useConnectionFlows";
import type { ViewState } from "../state/useView";
import { formatRenewsUntil } from "./connectionsText";
import { DeviceCodeCard, type CardMark, type DeviceCodeCardProps } from "./DeviceCodeCard";
import "./connections.styles.css";

/**
 * The Connections popover (Floorplan spec §2.6, §6.5; S3 #211): the only place auth status shows
 * on the Floor. Databricks and GitHub side by side (stacked on a phone), each a
 * `DeviceCodeCard`, their dots joined by a hairline that turns solid when both are on. On open,
 * focus goes to the one thing needed (an ended sign-in, then GitHub, then the background
 * sign-in); when one connects and the other still needs the owner, focus moves on to it.
 */

type Need = "databricks" | "github" | null;

function databricksMark(d: DatabricksSide): CardMark {
  const state = d.background.state;
  // Signing in again while still signed in: runs keep going meanwhile, so the dot stays on
  if (d.flow) return state === "on" ? "on" : "pending";
  return state === "on" ? "on" : state === "expired" ? "expired" : state === "unavailable" ? "not_set_up" : "off";
}

function githubMark(g: GitHubSide): CardMark {
  if (g.flow) return "pending";
  return g.state === "connected" ? "on" : g.state === "not_set_up" ? "not_set_up" : "off";
}

/** The Next line's order (§2.4): an ended sign-in, then GitHub, then the background sign-in. */
function needOf(d: DatabricksSide, g: GitHubSide): Need {
  if (d.flow || g.flow) return null;
  if (d.background.state === "expired") return "databricks";
  if (g.state === "disconnected") return "github";
  if (d.background.state === "off") return "databricks";
  return null;
}

function backgroundLine(bg: DatabricksSide["background"], now: Date): string {
  switch (bg.state) {
    case "on":
      return bg.expires_at
        ? `Runs keep going until ${formatRenewsUntil(Math.floor(Date.parse(bg.expires_at) / 1000), now)}.`
        : "Runs keep going for 24 hours.";
    case "expired":
      return "Your sign-in ended. Sign in again to keep runs going.";
    case "unavailable":
      return bg.unavailable_reason ?? "Signing in with a code isn't turned on for this workspace. Ask your admin.";
    default:
      return "Sign in with a code so runs keep going for 24 hours.";
  }
}

const data = (text: string) => <span className="fp-data">{text}</span>;

/**
 * Who the owner is, in words that agree with the dot and the button (#269): "Signed in" only
 * while the background sign-in is on. Otherwise it names the workspace account the app knows
 * them by, as a fact about now (the code sign-in itself is not checked against it).
 */
function identityLine(state: DatabricksSide["background"]["state"], who: string): ReactNode {
  if (state === "on") return <>Signed in as {data(who)}</>;
  const lead = state === "unavailable" ? "" : state === "expired" ? "Not signed in. " : "Not signed in yet. ";
  return (
    <>
      {lead}Your workspace account: {data(who)}.
    </>
  );
}

/** The Databricks card's props; FirstRun's Connect station draws the same two cards inline (S6). */
export function databricksCard(
  view: ConnectionsView,
  d: DatabricksSide,
  flows: ConnectionFlows,
  now: Date
): DeviceCodeCardProps {
  const state = d.background.state;
  const lines: ReactNode[] = [
    identityLine(state, view.owner.display_name ?? view.owner.user_name),
    backgroundLine(d.background, now),
  ];
  if (view.missing_tools.length > 0) {
    lines.push(`This install is missing ${view.missing_tools.join(", ")}. Ask whoever installed PartyFact.`);
  }
  return {
    provider: "databricks",
    title: "Databricks",
    site: "Databricks",
    mark: databricksMark(d),
    lines,
    flow: d.flow,
    primary:
      state === "unavailable"
        ? null
        : {
            label: d.restart ? "Start again" : state === "off" || state === "pending" ? "Sign in with a code" : "Sign in again",
            busyLabel: "Getting a code…",
            busy: d.busy === "start",
            needed: state !== "on",
            onClick: flows.startDatabricks,
          },
    secondary:
      state === "on"
        ? { label: "Sign out", busyLabel: "Signing out…", busy: d.busy === "sign_out", onClick: flows.signOutDatabricks }
        : null,
    error: d.error,
    confirming: d.busy === "confirm",
    onConfirm: flows.confirmDatabricks,
    onCancel: flows.cancelDatabricks,
    allowedHosts: view.allowed_link_hosts,
  };
}

export function githubCard(view: ConnectionsView, g: GitHubSide, flows: ConnectionFlows): DeviceCodeCardProps {
  const lines: ReactNode[] =
    g.state === "connected"
      ? [<>Connected as {data(g.login ?? "your GitHub account")}</>]
      : g.state === "not_set_up"
        ? ["Not set up", "GitHub isn't set up on this install. Ask whoever installed PartyFact."]
        : ["Not connected", "Needed so runs can open pull requests."];
  return {
    provider: "github",
    title: "GitHub",
    site: "GitHub",
    mark: githubMark(g),
    lines,
    flow: g.flow,
    primary:
      g.state === "disconnected" || g.state === "pending"
        ? {
            label: g.restart ? "Start again" : "Connect GitHub",
            busyLabel: "Getting a code…",
            busy: g.busy === "start",
            needed: true,
            onClick: flows.startGitHub,
          }
        : null,
    secondary:
      g.state === "connected"
        ? { label: "Disconnect", busyLabel: "Disconnecting…", busy: g.busy === "disconnect", onClick: flows.disconnectGitHub }
        : null,
    error: g.error,
    confirming: false,
    onCancel: flows.cancelGitHub,
    allowedHosts: view.allowed_link_hosts,
  };
}

export function ConnectionsPopover({
  connections,
  flows,
  now,
}: {
  connections: ViewState<ConnectionsView>;
  flows: ConnectionFlows;
  now: Date;
}) {
  const rootRef = useRef<HTMLDivElement>(null);
  const view = connections.view;
  const d = flows.databricks;
  const g = flows.github;
  const ready = Boolean(view && d && g);
  const need = d && g ? needOf(d, g) : null;

  // Focus the one thing needed: once when the cards first draw (after the dialog takes focus),
  // and again whenever a sign-in completes and the other still needs the owner
  const focusNeed = useRef(need);
  focusNeed.current = need;
  const focus = () =>
    rootRef.current?.querySelector<HTMLElement>(`.fp-dcc[data-provider="${focusNeed.current}"] [data-primary]`)?.focus();
  useEffect(() => {
    if (!ready) return;
    const timer = window.setTimeout(focus, 0);
    return () => window.clearTimeout(timer);
  }, [ready]);
  const onCount = (d && databricksMark(d) === "on" ? 1 : 0) + (g && githubMark(g) === "on" ? 1 : 0);
  const shownOn = useRef(onCount);
  useEffect(() => {
    // The card that just connected parked focus on its own head (or it fell to the page)
    const parked = document.activeElement === document.body || document.activeElement?.classList.contains("fp-dcc-head");
    if (onCount > shownOn.current && parked) focus();
    shownOn.current = onCount;
  }, [onCount]);

  if (!view || !d || !g) {
    if (!connections.error) return <p className="fp-muted">Checking your sign-ins…</p>;
    return (
      <div className="fp-dcc-actions">
        <p className="fp-muted">Couldn&apos;t check your sign-ins.</p>
        <button
          type="button"
          className="fp-dcc-btn"
          onClick={() => void connections.slice.load().then((commit) => commit())}
        >
          Try again
        </button>
      </div>
    );
  }

  return (
    <div className="fp-conns" data-joined={onCount === 2} ref={rootRef}>
      <span className="fp-conns-joint" aria-hidden="true" />
      <DeviceCodeCard {...databricksCard(view, d, flows, now)} />
      <DeviceCodeCard {...githubCard(view, g, flows)} />
      <p className="fp-visually-hidden" aria-live="polite">
        {flows.announcement}
      </p>
    </div>
  );
}
