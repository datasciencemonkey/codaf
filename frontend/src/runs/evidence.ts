/**
 * A run's results, as the Floor reads them (#145, #181): the app-built evidence pack and the
 * injection judge's score. Kept from the retired run card (`RunResults`, S9 #249).
 *
 * Judge flags come in two kinds (owner decision 2026-12-19): **blocked** (score >= 0.9, or a
 * judge failure that failed closed) and **flagged, not blocked** (0.8 <= score < 0.9).
 *
 * The evidence pack (#181) is app-built after the bundle check (validate_pwaf ran in the app on
 * the published commit) and served from Lakebase. Its links must be this run's evidence
 * downloads (`/api/runs/<run>/evidence/<n>` or `.zip`); anything else is dropped.
 */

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

/** Two decimals, truncated: a 0.8999 flag must never read as a blocking "0.90". */
export function judgeScore(p: number): string {
  return (Math.floor(p * 100 + 1e-6) / 100).toFixed(2);
}
