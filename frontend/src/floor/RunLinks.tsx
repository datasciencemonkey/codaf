import { useRef, type ReactNode } from "react";
import type { RunView } from "../api/types";
import { allowedHref } from "./approvalText";
import { parseEvidence } from "../runs/evidence";
import { bayLabel, clockTime } from "./runsModel";
import "./runs.styles.css";

/**
 * A run's Sandbox, Omni session and trace (Floorplan spec §2.3, §6.6, §8.1). Each is a link
 * only for a real https URL on a host the contract allows (`ConnectionsView.allowed_link_hosts`);
 * otherwise it is plain words for its honest state: "Sandbox starting…", "Sandbox running"
 * (no link format yet), "Sandbox deleted 14:02". An ended Omni session keeps its link ("Omni
 * session ↗ · ended 01:44"); a null one is left out of a bay and said plainly in the focused one. A link that becomes real draws its underline in once (§4.2 #6).
 */

/** The URL when it is https on an allowed host, else null: the Needs you cards' own check. */
export const safeUrl = allowedHref;

export function OutArrow() {
  return (
    <svg className="fp-out" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
      <path d="M3 7 7 3M3.5 3H7v3.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
    </svg>
  );
}

/** An outbound link that opens in a new tab; draws in when it was not real at first render. */
export function OutLink({ href, children, className = "fp-run-link" }: { href: string; children: ReactNode; className?: string }) {
  const label = typeof children === "string" ? `${children} (opens in a new tab)` : undefined;
  return (
    <a className={className} href={href} target="_blank" rel="noopener noreferrer" aria-label={label}>
      {children}
      <OutArrow />
    </a>
  );
}

/**
 * What GitHub last said about a run's pull request (`PullRequestView.state`, #220), once it is
 * final: merged, or closed without merging. Open, or not asked yet (null), says nothing: the
 * PR link already says it was opened. Shape and word, never colour alone.
 */
export function PrState({ pr, long = false }: { pr: RunView["pr"]; long?: boolean }) {
  const state = pr?.state;
  if (state !== "merged" && state !== "closed") return null;
  return (
    <span className="fp-pr-state" data-pr-state={state}>
      <svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
        {state === "merged" ? <path d="M2 5.5 4 7.5 8 2.5" /> : <path d="M2.5 2.5 7.5 7.5M7.5 2.5 2.5 7.5" />}
      </svg>
      {state === "merged" ? "Merged" : long ? "Closed without merging" : "Closed"}
    </span>
  );
}

function Plain({ children, kind }: { children: ReactNode; kind: string }) {
  return (
    <span className="fp-run-link-text" data-link={kind}>
      {children}
    </span>
  );
}

/**
 * True once the run's own URL turns real after the first render: the reveal plays for that state
 * change only, and never because the allowed hosts arrived after the bay did.
 */
function useArrived(url: string | null | undefined): boolean {
  const first = useRef(url ?? null);
  return Boolean(url) && first.current === null;
}

function SandboxLink({ sandbox, allowedHosts, detail }: { sandbox: RunView["sandbox"]; allowedHosts: readonly string[]; detail: boolean }) {
  // The owner's reusable Sandbox (#290) is kept after the run: its link stays live
  const kept = sandbox?.state === "ended" && sandbox.reusable === true;
  const live = sandbox?.state === "running" || kept;
  const url = live ? safeUrl(sandbox.url, allowedHosts) : null;
  const arrived = useArrived(live ? sandbox.url : null);
  if (!sandbox) return <Plain kind="sandbox">Sandbox not started yet</Plain>;
  const name = detail ? `Sandbox ${sandbox.name}` : "Sandbox";
  switch (sandbox.state) {
    case "starting":
      return <Plain kind="sandbox">{detail ? `${name} · starting…` : "Sandbox starting…"}</Plain>;
    case "running":
      if (url) {
        return (
          <span className="fp-run-link-slot" data-link="sandbox" data-arrived={arrived || undefined}>
            <OutLink href={url}>{name}</OutLink>
          </span>
        );
      }
      return <Plain kind="sandbox">{detail ? `${name} · running` : "Sandbox running"}</Plain>;
    case "ended":
      if (kept && url) {
        return (
          <span className="fp-run-link-slot" data-link="sandbox" data-arrived={arrived || undefined}>
            <OutLink href={url}>{name}</OutLink>
          </span>
        );
      }
      if (kept) return <Plain kind="sandbox">{detail ? `${name} · kept for later runs` : "Sandbox kept"}</Plain>;
      return <Plain kind="sandbox">{detail ? `${name} · ended` : "Sandbox ended"}</Plain>;
    default: {
      const at = clockTime(sandbox.deleted_at);
      return <Plain kind="sandbox">{at ? `Sandbox deleted ${at}` : "Sandbox deleted"}</Plain>;
    }
  }
}

function OmniLink({ session, allowedHosts, detail }: { session: RunView["omni_session"]; allowedHosts: readonly string[]; detail: boolean }) {
  // The session outlives its Sandbox (`_omni_session`): an ended one keeps its link
  const linked = session?.state === "live" || session?.state === "ended" ? session.url : null;
  const url = safeUrl(linked, allowedHosts);
  const arrived = useArrived(linked);
  if (!session) return detail ? <Plain kind="omni">No Omni session</Plain> : null;
  switch (session.state) {
    case "starting":
      return <Plain kind="omni">Omni session starting…</Plain>;
    case "live":
      return url ? (
        <span className="fp-run-link-slot" data-link="omni" data-arrived={arrived || undefined}>
          <OutLink href={url}>Omni session</OutLink>
        </span>
      ) : (
        <Plain kind="omni">Omni session live</Plain>
      );
    default: {
      const at = clockTime(session.ended_at);
      return url ? (
        <span className="fp-run-link-slot" data-link="omni" data-arrived={arrived || undefined}>
          <OutLink href={url}>Omni session</OutLink>
          <span className="fp-run-link-note">{at ? ` · ended ${at}` : " · ended"}</span>
        </span>
      ) : (
        <Plain kind="omni">{at ? `Session ended ${at}` : "Session ended"}</Plain>
      );
    }
  }
}

/**
 * "Watch live in Omni ↗" at the top of the focused bay while the run's Omni session is live on an
 * allowed host (#260): the owner never saw one come up when it was only in the footer. It draws
 * in with the link reveal when it goes live while the bay is open; the Floor's live region says
 * "its Omni session is live" once. Ended, it is the footer's "Omni session ↗ · ended" again.
 */
export function OmniWatch({ session, allowedHosts }: { session: RunView["omni_session"]; allowedHosts: readonly string[] }) {
  const live = session?.state === "live" ? session.url : null;
  const arrived = useArrived(live);
  const url = safeUrl(live, allowedHosts);
  if (!url) return null;
  return (
    <p className="fp-detail-watch">
      <span className="fp-run-link-slot" data-link="omni-watch" data-arrived={arrived || undefined}>
        <OutLink href={url}>Watch live in Omni</OutLink>
      </span>
    </p>
  );
}

export function RunLinks({
  sandbox,
  omniSession,
  traceUrl,
  allowedHosts,
  detail = false,
}: {
  sandbox: RunView["sandbox"];
  omniSession: RunView["omni_session"];
  traceUrl: string | null;
  allowedHosts: readonly string[];
  /** The focused bay: the Sandbox's name, a word for a missing session, and the trace. */
  detail?: boolean;
}) {
  const trace = detail ? safeUrl(traceUrl, allowedHosts) : null;
  return (
    <span className="fp-run-links">
      <SandboxLink sandbox={sandbox} allowedHosts={allowedHosts} detail={detail} />
      <OmniLink session={omniSession} allowedHosts={allowedHosts} detail={detail} />
      {trace && (
        <span className="fp-run-link-slot" data-link="trace">
          <OutLink href={trace}>Trace</OutLink>
        </span>
      )}
    </span>
  );
}

function DownArrow() {
  return (
    <svg className="fp-out" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
      <path d="M5 2v6M2.5 5.5 5 8l2.5-2.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
    </svg>
  );
}

/** The evidence pack's verdict (PASS, WARN or FAIL), when the run built one. */
export function Verdict({ run }: { run: RunView }) {
  const pack = parseEvidence(run.evidence, run.run_id);
  const verdict = pack?.status === "built" ? pack.pwaf.overall : null;
  return verdict ? (
    <span className="fp-verdict" data-verdict={verdict}>
      {verdict}
    </span>
  ) : null;
}

/**
 * What a finished run produced, on its row: its pull request (and, once GitHub says so, merged
 * or closed), its evidence pack (a download, only when it is this run's own evidence route) and
 * the pack's verdict.
 */
export function OutputLinks({ run, allowedHosts }: { run: RunView; allowedHosts: readonly string[] }) {
  const pr = run.pr ? safeUrl(run.pr.url, allowedHosts) : null;
  const pack = parseEvidence(run.evidence, run.run_id);
  return (
    <>
      {run.pr && (pr ? <OutLink href={pr}>{`PR #${run.pr.number}`}</OutLink> : <span>{`PR #${run.pr.number}`}</span>)}
      <PrState pr={run.pr} />
      {pack?.zip_url && (
        <a className="fp-run-link" href={pack.zip_url} download aria-label={`Evidence pack for run ${bayLabel(run.seq)} (download)`}>
          Evidence
          <DownArrow />
        </a>
      )}
      <Verdict run={run} />
    </>
  );
}
