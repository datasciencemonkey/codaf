import { isAllowedOpenUrl } from "../a2ui/A2UISurface";
import "./runResults.styles.css";

/**
 * Run results (#145): what a finished (or stuck) Sandbox run produced, inside its run card.
 *
 * Fed by the `results` object `/api/runs` attaches to every run. Most of it comes from the
 * agent-writable run folder (result.json summary, hook logs), so every string is rendered as a
 * React text node (no HTML, no Markdown), the PR link must pass the open-URL allowlist, and the
 * guardrail lists are labelled as a convenience copy, not an audit record.
 *
 * Judge flags come in two kinds (owner decision 2026-12-19): **blocked** (score >= 0.9, or a
 * judge failure that failed closed) and **flagged, not blocked** (0.8 <= score < 0.9: the output
 * reached the agent with an untrusted-content warning). Each item carries its own pill.
 *
 * The evidence pack (#181) is app-built after the bundle check (validate_pwaf ran in the app on
 * the published commit) and served from Lakebase. Its links must be this run's evidence
 * downloads (`/api/runs/<run>/evidence/<n>` or `.zip`); anything else is dropped.
 */

export interface HookDenial {
  tool: string | null;
  layer: string | null;
  reason: string | null;
  command: string | null;
}

export interface JudgeFlag {
  tool: string | null;
  probability: number | null;
  /** true: the judge blocked the output. false: it flagged it and let it through. */
  blocked: boolean;
}

export interface EvidenceFileLink {
  name: string;
  kind: string;
  size: number;
  url: string;
}

export interface EvidencePackData {
  /** "failed": the app could not build the pack; `reason` says why and there is nothing to download. */
  status: "built" | "failed";
  reason: string | null;
  title: string | null;
  programme: string | null;
  pr_url: string | null;
  pwaf: {
    overall: "PASS" | "WARN" | "FAIL" | null;
    summary: { PASS: number; FAIL: number; WARN: number; SKIP: number };
  };
  user_agent: { found: boolean; hits_total: number };
  /** PartyFact's own hard-coded workspace URL / warehouse scan (#187); absent on older packs. */
  url_scan: { found: boolean; hits_total: number };
  build_report: "found" | "missing";
  files: EvidenceFileLink[];
  zip_url: string | null;
  stored_in: string | null;
}

export interface RunResultsData {
  outcome: string;
  recorded: boolean;
  result_status: string | null;
  summary: string | null;
  reason: string | null;
  failure_reason: string | null;
  hook_denials: HookDenial[];
  hook_denials_total: number;
  judge_flags: JudgeFlag[];
  judge_flags_total: number;
  /** How many of `judge_flags_total` blocked; the rest were flagged and not blocked. */
  judge_blocked_total: number;
  sign_in_required: boolean;
  convenience_only: boolean;
  /** #181: the app-built evidence pack, or null when the run has none. */
  evidence: EvidencePackData | null;
}

export interface RunResultsProps {
  runId: string;
  state: string;
  /** The run's execution target ("sandbox", "in_app"): picks truthful in-progress wording. */
  target?: string;
  results: RunResultsData;
  prUrl?: string | null;
  workspaceHost: string;
}

type Json = Record<string, unknown>;

const isObject = (v: unknown): v is Json => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);
const count = (v: unknown, floor: number): number =>
  typeof v === "number" && Number.isInteger(v) && v >= floor ? v : floor;

const OVERALL = new Set(["PASS", "WARN", "FAIL"]);
const EVIDENCE_URL = /^\/api\/runs\/[A-Za-z0-9_.%-]{1,200}\/evidence(?:\/\d{1,3}|\.zip)$/;

/** A same-origin evidence download of `runId` (of any run when the caller has no id). */
function evidenceUrl(v: unknown, runId: string | null, zip: boolean): string | null {
  if (typeof v !== "string" || !EVIDENCE_URL.test(v) || v.endsWith(".zip") !== zip) return null;
  if (runId === null) return v;
  return v.startsWith(`/api/runs/${encodeURIComponent(runId)}/evidence`) ? v : null;
}

/** The `results.evidence` object, or null. Links survive only as this run's downloads. */
export function parseEvidence(raw: unknown, runId: string | null = null): EvidencePackData | null {
  if (!isObject(raw)) return null;
  const pwaf = isObject(raw.pwaf) ? raw.pwaf : {};
  const sums = isObject(pwaf.summary) ? pwaf.summary : {};
  const ua = isObject(raw.user_agent) ? raw.user_agent : {};
  const urls = isObject(raw.url_scan) ? raw.url_scan : {};
  const files: EvidenceFileLink[] = [];
  for (const f of Array.isArray(raw.files) ? raw.files : []) {
    if (!isObject(f)) continue;
    const name = str(f.name);
    const url = evidenceUrl(f.url, runId, false);
    if (name && url) files.push({ name, kind: str(f.kind) ?? "", size: count(f.size, 0), url });
  }
  const overall = typeof pwaf.overall === "string" && OVERALL.has(pwaf.overall) ? pwaf.overall : null;
  const failed = raw.status === "failed";
  return {
    status: failed ? "failed" : "built",
    reason: failed ? str(raw.reason) : null,
    title: str(raw.title),
    programme: str(raw.programme),
    pr_url: str(raw.pr_url),
    pwaf: {
      overall: overall as EvidencePackData["pwaf"]["overall"],
      summary: {
        PASS: count(sums.PASS, 0),
        FAIL: count(sums.FAIL, 0),
        WARN: count(sums.WARN, 0),
        SKIP: count(sums.SKIP, 0),
      },
    },
    user_agent: { found: ua.found === true, hits_total: count(ua.hits_total, 0) },
    url_scan: { found: urls.found === true, hits_total: count(urls.hits_total, 0) },
    build_report: raw.build_report === "found" ? "found" : "missing",
    files: failed ? [] : files,
    zip_url: failed ? null : evidenceUrl(raw.zip_url, runId, true),
    stored_in: str(raw.stored_in),
  };
}

/**
 * The API's `results` object, or `null` for anything that is not that shape. With `runId`, the
 * evidence links must be that run's downloads.
 */
export function parseRunResults(raw: unknown, runId: string | null = null): RunResultsData | null {
  if (!isObject(raw) || typeof raw.outcome !== "string" || !raw.outcome) return null;
  const denials: HookDenial[] = (Array.isArray(raw.hook_denials) ? raw.hook_denials : [])
    .filter(isObject)
    .map((d) => ({
      tool: str(d.tool),
      layer: str(d.layer),
      reason: str(d.reason),
      command: str(d.command),
    }));
  const flags: JudgeFlag[] = (Array.isArray(raw.judge_flags) ? raw.judge_flags : [])
    .filter(isObject)
    .map((f) => ({
      tool: str(f.tool),
      probability:
        typeof f.probability === "number" && f.probability >= 0 && f.probability <= 1
          ? f.probability
          : null,
      blocked: f.blocked === true,
    }));
  const flagsTotal = count(raw.judge_flags_total, flags.length);
  const listedBlocked = flags.filter((f) => f.blocked).length;
  // At least the listed blocks, at most the total minus the listed flags that did not block.
  // Events from before the field (every judge flag was then a block) take the upper bound.
  const blockedMax = flagsTotal - (flags.length - listedBlocked);
  const rawBlocked = raw.judge_blocked_total;
  const stated =
    typeof rawBlocked === "number" && Number.isInteger(rawBlocked) ? rawBlocked : blockedMax;
  const blockedTotal = Math.min(Math.max(stated, listedBlocked), blockedMax);
  return {
    outcome: raw.outcome,
    recorded: raw.recorded === true,
    result_status: str(raw.result_status),
    summary: str(raw.summary),
    reason: str(raw.reason),
    failure_reason: str(raw.failure_reason),
    hook_denials: denials,
    hook_denials_total: count(raw.hook_denials_total, denials.length),
    judge_flags: flags,
    judge_flags_total: flagsTotal,
    judge_blocked_total: blockedTotal,
    sign_in_required: raw.sign_in_required === true,
    convenience_only: raw.convenience_only !== false,
    evidence: parseEvidence(raw.evidence, runId),
  };
}

interface OutcomeView {
  label: string;
  tone: "landed" | "warn" | "drafted" | "info" | "neutral";
  /** Heading over `reason`, when the outcome comes with one. */
  reasonLabel?: string;
}

function outcomeView(outcome: string, state: string, target?: string): OutcomeView {
  switch (outcome) {
    case "pr_opened":
      return { label: "Pull request opened", tone: "landed" };
    case "no_changes":
      return { label: "No changes", tone: "neutral", reasonLabel: "What happened" };
    case "hardening_failed":
      return { label: "Worker hardening failed", tone: "warn", reasonLabel: "Why it stopped" };
    case "failed":
      return { label: "Run failed", tone: "warn", reasonLabel: "Why it failed" };
    case "needs_human":
      return { label: "Needs you", tone: "warn", reasonLabel: "Why it needs you" };
    case "sign_in_required":
      return { label: "Waiting for sign-in", tone: "warn" };
    case "queued":
      return { label: "Queued for the 6-check Gate", tone: "info" };
    case "in_progress":
      if (state === "publishing") return { label: "Publishing the pull request", tone: "info" };
      return {
        label: target === "sandbox" ? "Running in a guarded Sandbox" : "Running",
        tone: "info",
      };
    case "awaiting_input":
      return { label: "Waiting for your answer", tone: "drafted" };
    case "cancelled":
      return { label: "Cancelled", tone: "neutral" };
    default:
      return { label: outcome.replace(/_/g, " "), tone: "neutral" };
  }
}

/** Two decimals, truncated: a 0.8999 flag must never read as a blocking "0.90". */
export function judgeScore(p: number): string {
  return (Math.floor(p * 100 + 1e-6) / 100).toFixed(2);
}

/** "3 blocked · 2 flagged, not blocked", leaving out a zero part. Shared with the Attention Queue. */
export function judgeCounts(blocked: number, total: number): string {
  const flaggedOnly = total - blocked;
  const parts: string[] = [];
  if (blocked > 0) parts.push(`${blocked} blocked`);
  if (flaggedOnly > 0) parts.push(`${flaggedOnly} flagged, not blocked`);
  return parts.join(" · ");
}

function fileSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`;
}

function EvidencePack({ runId, pack }: { runId: string; pack: EvidencePackData }) {
  const { PASS, WARN, FAIL } = pack.pwaf.summary;
  const tone = (pack.pwaf.overall ?? "none").toLowerCase();
  return (
    <div className="codaf-rr-evidence" data-testid={`run-evidence-${runId}`}>
      <div className="codaf-rr-evidence-head">
        <span className="codaf-rr-label">
          Evidence pack{pack.programme ? ` · ${pack.programme}` : ""}
        </span>
        {pack.zip_url && (
          <a className="codaf-btn-link codaf-rr-evidence-zip" href={pack.zip_url} download>
            Download pack (.zip)
          </a>
        )}
      </div>
      {pack.title && <p className="codaf-rr-evidence-title">{pack.title}</p>}
      {pack.status === "failed" ? (
        <p className="codaf-rr-text" data-testid="evidence-failed">
          The evidence pack could not be built{pack.reason ? `: ${pack.reason}` : "."}
        </p>
      ) : (
        <div className="codaf-rr-evidence-facts">
          <span className={`codaf-rr-pwaf is-${tone}`} data-testid="evidence-pwaf">
            validate_pwaf: {pack.pwaf.overall ?? "not run"}
          </span>
          <span>{`${PASS} pass · ${WARN} warn · ${FAIL} fail`}</span>
          <span>
            {pack.user_agent.found ? "User-Agent found" : "User-Agent not found"}
          </span>
          {pack.url_scan.found && (
            <span>{`${pack.url_scan.hits_total} hard-coded URL or warehouse lines`}</span>
          )}
          <span>
            {pack.build_report === "found" ? "Build report found" : "Build report missing"}
          </span>
        </div>
      )}
      {pack.files.length > 0 && (
        <ul className="codaf-rr-evidence-files">
          {pack.files.map((f) => (
            <li key={f.url} className="codaf-rr-evidence-file">
              <a className="codaf-mono" href={f.url} download>
                {f.name}
              </a>
              <span className="codaf-rr-evidence-size">{fileSize(f.size)}</span>
            </li>
          ))}
        </ul>
      )}
      {pack.stored_in && (
        <p className="codaf-rr-note">
          Built in the app from the published commit. A copy is in the run folder:{" "}
          <code className="codaf-rr-item-cmd">{pack.stored_in}</code>
        </p>
      )}
    </div>
  );
}

function prNumber(url: string): string | null {
  const m = /\/pull\/(\d+)(?:[/?#]|$)/.exec(url);
  return m ? m[1] : null;
}

/**
 * Opens the header's "Sign in with secure code" control, which owns the sign-in flow. An open
 * panel is left open (its trigger toggles). With no trigger the header still shows a stale
 * "signed in", so ask it to re-check its status (it refreshes on visibilitychange).
 */
export function openSecureCodeSignIn(): void {
  const panel = document.querySelector<HTMLElement>(".codaf-sc-panel");
  if (panel) {
    panel.scrollIntoView?.({ block: "nearest" });
    return;
  }
  const trigger = document.querySelector<HTMLButtonElement>('[data-testid="secure-code-sign-in"]');
  if (!trigger) {
    document.dispatchEvent(new Event("visibilitychange"));
    return;
  }
  trigger.scrollIntoView?.({ block: "nearest" });
  trigger.click();
}

export function RunResults({
  runId,
  state,
  target,
  results,
  prUrl,
  workspaceHost,
}: RunResultsProps) {
  const view = outcomeView(results.outcome, state, target);
  const safePr = prUrl && isAllowedOpenUrl(prUrl, workspaceHost) ? prUrl : null;
  const prLabel = safePr
    ? `Open pull request${prNumber(safePr) ? ` #${prNumber(safePr)}` : ""} ↗`
    : null;
  const moreDenials = results.hook_denials_total - results.hook_denials.length;
  const moreFlags = results.judge_flags_total - results.judge_flags.length;
  const guardrails = results.hook_denials_total > 0 || results.judge_flags_total > 0;

  return (
    <section
      className={`codaf-rr is-${view.tone}`}
      data-testid={`run-results-${runId}`}
      aria-label={`Results for ${runId}`}
    >
      <div className="codaf-rr-head">
        <span className="codaf-rr-label">Result</span>
        <strong className="codaf-rr-outcome" data-testid="run-results-outcome">
          {view.label}
        </strong>
        {results.result_status && (
          <span className="codaf-rr-chip codaf-mono">result.json: {results.result_status}</span>
        )}
      </div>

      {results.sign_in_required && (
        <div className="codaf-rr-signin" role="status">
          <p className="codaf-rr-signin-title">Sign in with secure code to continue</p>
          <p className="codaf-rr-text">
            This run keeps going in its Sandbox, but PartyFact reads its results with your
            secure-code sign-in. Sign in again and the results land here.
          </p>
          <button type="button" className="btn-primary" onClick={openSecureCodeSignIn}>
            Sign in with secure code
          </button>
        </div>
      )}

      {results.reason && view.reasonLabel && (
        <div className="codaf-rr-block">
          <span className="codaf-rr-label">{view.reasonLabel}</span>
          <p className="codaf-rr-text">{results.reason}</p>
        </div>
      )}

      {results.summary && (
        <div className="codaf-rr-block">
          <span className="codaf-rr-label">Agent summary · untrusted text</span>
          <p className="codaf-rr-text">{results.summary}</p>
        </div>
      )}

      {prLabel && safePr && (
        <a className="codaf-btn-link codaf-rr-pr" href={safePr} target="_blank" rel="noopener noreferrer">
          {prLabel}
        </a>
      )}

      {results.evidence && <EvidencePack runId={runId} pack={results.evidence} />}

      {guardrails && (
        <div className="codaf-rr-guard" data-testid={`run-guardrails-${runId}`}>
          <p className="codaf-rr-note">
            Guardrail activity: convenience copy from the run folder, not an audit record.
          </p>
          {results.hook_denials_total > 0 && (
            <div className="codaf-rr-list-wrap">
              <span className="codaf-rr-label">Hook denials ({results.hook_denials_total})</span>
              <ul className="codaf-rr-list">
                {results.hook_denials.map((d, i) => (
                  <li key={i} className="codaf-rr-item">
                    <span className="codaf-rr-item-meta">
                      {d.tool ?? "tool"}
                      {d.layer ? ` · ${d.layer}` : ""}
                    </span>
                    {d.reason && <span className="codaf-rr-item-reason">{d.reason}</span>}
                    {d.command && <code className="codaf-rr-item-cmd">{d.command}</code>}
                  </li>
                ))}
              </ul>
              {moreDenials > 0 && (
                <p className="codaf-rr-more">+ {moreDenials} more in the run folder</p>
              )}
            </div>
          )}
          {results.judge_flags_total > 0 && (
            <div className="codaf-rr-list-wrap">
              <span className="codaf-rr-label">Judge flags ({results.judge_flags_total})</span>
              <p className="codaf-rr-counts">
                {judgeCounts(results.judge_blocked_total, results.judge_flags_total)}
              </p>
              <ul className="codaf-rr-list">
                {results.judge_flags.map((f, i) => (
                  <li
                    key={i}
                    className={`codaf-rr-item codaf-rr-judge ${f.blocked ? "is-blocked" : "is-flagged"}`}
                    data-testid="judge-flag"
                  >
                    <span className="codaf-rr-judge-row">
                      <span className="codaf-rr-pill">
                        {f.blocked ? "Blocked" : "Flagged, not blocked"}
                      </span>
                      <span className="codaf-rr-item-meta">
                        {f.tool ?? "tool"}
                        {f.probability !== null ? ` · score ${judgeScore(f.probability)}` : ""}
                      </span>
                    </span>
                    <span className="codaf-rr-judge-note">
                      {f.blocked
                        ? "The output was blocked and the agent was told not to act on it."
                        : "Not blocked: the output reached the agent with an untrusted-content warning."}
                    </span>
                  </li>
                ))}
              </ul>
              {moreFlags > 0 && <p className="codaf-rr-more">+ {moreFlags} more in the run folder</p>}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
