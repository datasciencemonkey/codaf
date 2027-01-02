import type { ChecklistItem, CopiedQuestion, Evidence, FileKind, Manifest, NextStep, PackageView, Point, SeenSecret, ValidationFile, ValidationSettings, ValidationSummary, ValidationView } from "../validations";
import { sha256Bytes } from "./sha256.fake";
import { CONNECTED_FACTS, CONNECTED_ITEMS, type FakeItem } from "./checklist.fake";
import { confirmCard, factViews, interviewView, saveCard, type FakeCard } from "./interview.fake";
import { numbered, planView, type FakePlan } from "./recordingPlan.fake";

/**
 * The validation half of the fake backend (#379): what `api/validations.py`, `status.py` and the
 * background runner do together, small enough to read. It answers with the contract's shapes and
 * the server's own words. `soon: true` is today's server, whose uploads, playback and check still
 * answer `not_available_yet`.
 */
interface Answer {
  status: number;
  body?: unknown;
  zip?: string;
}
type Body = Record<string, unknown>;

/** The view says of each whether it was answered and whether its clip is gone (#532). */
export type StoredPoint = Omit<Point, "answered" | "clip_withdrawn" | "own_look"> & { neverAnswered?: boolean; ownLook?: boolean };

export interface FakeValidation {
  id: string;
  partner: string;
  product: string;
  createdAt: string;
  track: ValidationView["track"];
  proposed: [ValidationView["track"], string] | null;
  expectations: string | null;
  userAgent: string | null;
  repo: string | null;
  facts: Record<string, { value: boolean; reason: string | null; at: string }>;
  points: StoredPoint[];
  files: ValidationFile[];
  evidence: Record<string, Evidence[]>;
  /** What the partner took out of the list after the demo, with the demos that were there (#567). */
  leftOut?: Record<string, string[]>;
  /** What spoke against an item and no longer counts. */
  earlier: NonNullable<Manifest["earlier_contradictions"]>;
  work: ValidationView["work"];
  /** How far the comparison is; the step's words count along, as the server's do. */
  comparison: ValidationView["comparison"];
  /** Evidence that was not compared, and why checking again would bring nothing. */
  notCompared: NonNullable<ValidationView["not_compared"]>;
  checkNote: string | null;
  /** The server's own words for a step that waits for a reason, in place of the usual ones. */
  says: [NextStep["who"], string] | null;
  /** The step those words belong to, when it is not the one worked out below. */
  code: Step | null;
  alerts: ValidationView["alerts"];
  /** What the partner copied in for this check to answer (#451). */
  questions: CopiedQuestion[];
  lastSent: number | null;
  sentAt: string | null;
  /** When the partner said that they told Databricks of it (#511). */
  toldAt: string | null;
  cycle: number;
  commit: string | null;
  /** The hash the owner approved. It counts only while the package still has it. */
  approved: string | null;
  /** What was sent, kept as it was. */
  sent: PackageView | null;
  /** What the server says once an approval no longer counts (#485). */
  ended?: PackageView["approval_ended"];
  leftover: string | null;
  /** What a reader wrote down that looks like a token, and what the partner said about it (#510). */
  seen?: SeenSecret[];
  /** The card of the interview, once the partner saved it (#568). */
  card?: FakeCard;
  /** The number of the demo script and what made it another one. None for one that is older than the numbers (#568). */
  plan?: FakePlan;
  /** The server made a script that it does not trust. */
  planFault?: boolean;
}

export interface ValidationsWorld {
  settings: ValidationSettings;
  list: FakeValidation[];
  /** Uploads, playback and the check answer "not available yet". */
  soon: boolean;
  /** The next send answers this. `anyway`: the package went out, and only the answer was lost. */
  sendAnswers: { status: number; code: string; message: string; stops?: string[]; anyway?: boolean } | null;
  refuseUpload: { name: string; status: number; code: string; message: string } | null;
}

export const DEMO_SECONDS = 96;
const DEMO_LIMIT = 900;
const demoLeft = (v: FakeValidation) => Math.max(0, DEMO_LIMIT - v.files.reduce((sum, f) => sum + (f.state === "checked" ? (f.duration_s ?? 0) : 0), 0));
const AT = "2026-12-27T15:00:00Z";

const item = (title: string, id: string, over: Partial<FakeItem> = {}): FakeItem => ({
  id, title, why: "Databricks asks this of every partner of this type.", ask: "Show it in your demo, or upload a document.",
  url: "https://isvpartners.databricks.com/docs/intro/partner-well-architected-reviews", must: true,
  who: "partner_proof", proof: [["demo", "document"]], when: [], ...over,
});
const OTHER_ITEMS: readonly FakeItem[] = [
  item("A recorded demo", "other.demo", { proof: [["demo"]] }),
  item("An architecture diagram", "other.diagram", { proof: [["diagram"]] }),
  item("Written setup documents", "other.docs", { proof: [["document"]] }),
];

export const noEvidence = (over: Partial<Evidence>): Evidence => ({
  source: "demo", answer: "supports", observed_at: AT, file_id: null, commit_sha: null, words: null, reasoning: null,
  citations: [], not_read: [], moments: [], labels: [], page: null, from_check: null, sound_read: null, log_window: null, log_rows: null, ...over,
});

const file = (id: string, kind: FileKind, name: string, over: Partial<ValidationFile> = {}): ValidationFile => ({
  file_id: id, kind, name, media_type: kind === "demo" ? "video/mp4" : "image/png", size_bytes: kind === "demo" ? 18_400_000 : 640_000,
  duration_s: kind === "demo" ? DEMO_SECONDS : null, state: "checked", reject_code: null, received_at: AT, seen_secrets: null, ...over,
});

const POINTS: readonly [number, string, string][] = [
  [6, "Signs in to Databricks with OAuth from the product's connection screen", "Continue with Databricks"],
  [21, "Lists the catalogs, schemas and tables the person may read", "main.sales.orders"],
  [44, "Runs a SQL query on a SQL warehouse and shows the result", "Warehouse: Serverless Starter"],
  [71, "Writes the finished table back to Unity Catalog", "Saved to main.sales.orders_clean"],
];
const points = (state: Point["state"], from = 0): StoredPoint[] =>
  POINTS.map(([start_s, title, seen], i) => ({
    point_id: `p${i + 1}`, title, detail: null, source: "demo", state: i < from ? "confirmed" : state,
    // As on the server: what an answered moment was read as is kept with it
    file_id: "demo1", start_s, evidence_text: seen, edited: false, read_as: i < from || state !== "proposed" ? title : null,
  }));

const EXPECTATIONS =
  "Acme Sync connects to a customer's Databricks workspace. A person signs in with OAuth, picks tables in Unity Catalog, and Acme Sync runs SQL on a warehouse to clean them and writes the result back.";

const blank = (id: string, product: string, over: Partial<FakeValidation> = {}): FakeValidation => ({
  id, partner: "Acme", product, createdAt: AT, track: null, proposed: null, expectations: null, userAgent: null, repo: null,
  facts: {}, points: [], files: [], evidence: {}, earlier: [], work: [], alerts: [], questions: [], lastSent: null, sentAt: null, toldAt: null, cycle: 1, commit: null, approved: null, sent: null, leftover: null, comparison: null, notCompared: [], checkNote: null, says: null, code: null, ...over,
  // Its own copy: an answer is written into it
  ...(over.facts && { facts: { ...over.facts } }),
});

const moment = (start_s: number, what: string, on_screen: string | null = null) => ({ start_s, end_s: start_s + 5, what, on_screen });
const shown = (at: number, what: string) => [noEvidence({ file_id: "demo1", moments: [moment(at, what)] })];
const PROVED: Record<string, Evidence[]> = {
  "connected.demo": shown(0, "The product connects to a workspace and is then used."),
  "connected.diagram": [noEvidence({ source: "diagram", file_id: "diagram1", labels: ["Acme Sync", "Unity Catalog", "SQL warehouse"] })],
  "connected.oauth.u2m": shown(8, "A person signs in through the Databricks consent page."),
  "connected.uc.namespace": shown(22, "Tables are listed as catalog.schema.table."),
};
/** Answered already, so that the step below is about the item itself (#455). */
const yes = (...ids: string[]): FakeValidation["facts"] => Object.fromEntries(ids.map((id) => [id, { value: true, reason: null, at: AT }]));
const base = {
  facts: yes("uses_sql"),
  track: "connected_isv" as const, expectations: EXPECTATIONS, userAgent: "Acme_Sync", points: points("confirmed"),
  files: [file("demo1", "demo", "acme-sync-demo.mp4"), file("diagram1", "diagram", "architecture.png")],
};

/** One validation at every step a partner meets, newest first. */
export function everyStage(): FakeValidation[] {
  return [
    blank("describe", "Acme Sync"),
    blank("upload", "Acme Loader", { expectations: EXPECTATIONS }),
    blank("record", "Acme Scribe", { expectations: "Acme Scribe signs in and reads tables.", track: "connected_isv" }),
    blank("diagram", "Acme Notes", { expectations: EXPECTATIONS, files: [file("demo1", "demo", "notes.mp4")], points: points("confirmed") }),
    blank("reading", "Acme Stream", {
      expectations: EXPECTATIONS, files: base.files, work: [work("read_demo", "running", "demo1")],
    }),
    blank("points", "Acme Desk", { expectations: EXPECTATIONS, files: base.files, points: points("proposed", 1) }),
    blank("type", "Acme Share", {
      ...base, facts: {}, track: null, proposed: ["connected_isv", "The demo signs in to a customer's workspace and works on its tables from outside Databricks."],
    }),
    blank("prove", "Acme Pipeline", {
      ...base,
      evidence: {
        ...PROVED,
        "connected.uc.least_privilege": [noEvidence({ source: "partner", words: "Only SELECT on the chosen schema is needed." })],
        "connected.docs": [],
        "connected.guided_setup": [noEvidence({ answer: "not_found", file_id: "demo1" })],
      },
    }),
    blank("fix", "Acme Vault", {
      ...base, facts: yes("uses_sql", "writes_data"),
      evidence: {
        ...PROVED,
        "connected.uc.managed_tables": [
          noEvidence({ answer: "contradicts", file_id: "demo1", moments: [moment(73, "The save screen says External table, with a cloud storage path.", "Type: EXTERNAL")] }),
        ],
      },
    }),
    ready("review", "Acme Reports"),
    approvedOne(),
    sentOne(),
  ];
}

const GRANTS = "GRANT USE CATALOG ON CATALOG system TO `owner@example.com`;\nGRANT USE SCHEMA ON SCHEMA system.access TO `owner@example.com`;\nGRANT SELECT ON TABLE system.access.audit TO `owner@example.com`;";
const PAUSED = "hit a temporary problem. The app tries it again by itself within 5 minutes. You don't need to do anything.";

const GAPS = (items: string[]): NonNullable<ValidationView["not_compared"]> => [
  { source: "demo", file_id: "demo1", why: "The check did not finish because of an error.", item_ids: items },
  { source: "repo", file_id: null, why: "The check needs access that the app did not have.", item_ids: items.slice(0, 2) },
];

/** `_review`: what could still be done is a sentence, and holds nothing. */
const REVIEW = "Read exactly what will be sent, then approve it.";
const NOT_COMPARED = `${REVIEW} Some of your evidence was not compared. You can check again, or go on.`;
const COULD_WAIT = `${REVIEW} Some of your evidence is not compared yet. The app tries again by itself within 5 minutes. You can wait, or go on.`;
const CHANGED = `${REVIEW} Your words changed after the comparison. You can check again, or go on.`;

/** What speaks against an item, one validation for each way to clear it (#439). `fix` above is a clip. */
function everyWayOut(): FakeValidation[] {
  const commit = "4f1c2a90b7de3318c05a6f2e9d714b8860aa3c55";
  const against = (over: Partial<Evidence>) => noEvidence({ answer: "contradicts", ...over });
  return [
    blank("fixDiagram", "Acme Plans", {
      ...base, files: [base.files[0], file("diagram1", "diagram", "old-plan.png"), file("diagram2", "diagram", "new-plan.png")],
      evidence: { ...PROVED, "connected.diagram": [against({ source: "diagram", file_id: "diagram1", labels: ["Personal access token"] }), noEvidence({ source: "diagram", file_id: "diagram2", labels: ["OAuth"], page: 2 })] },
    }),
    blank("fixCode", "Acme Code", {
      ...base, facts: yes("uses_sql", "writes_data"), repo: "acme/vault", commit,
      evidence: { ...PROVED, "connected.uc.managed_tables": [against({ source: "repo", commit_sha: commit, reasoning: "It creates external tables.", citations: [{ path: "src/save.py", line: 12, text: "USING DELTA LOCATION" }] })] },
    }),
    blank("fixLogs", "Acme Rows", { ...base, facts: yes("uses_sql", "writes_data"), evidence: { ...PROVED, "connected.uc.managed_tables": [against({ source: "log", log_rows: 412 })] } }),
  ];
}

/** A 15 minute clip with 40 moments, one of them with a token, and the points of a clip that was removed (#532). */
function fortyPoints(): FakeValidation {
  const seen = Array.from({ length: 40 }, (_, i): StoredPoint => {
    const [, title, evidence_text] = POINTS[i % 4];
    return { point_id: `m${i + 1}`, title: `${title}, part ${i + 1}`, detail: null, source: "demo", state: "proposed", file_id: "long", start_s: 8 + Math.round(i * 21.7 + (i % 5) * 3), evidence_text, edited: false, read_as: null, ownLook: i === 24 };
  });
  const old = points("confirmed").map((p, i): StoredPoint => ({ ...p, point_id: `old${i}`, file_id: "old", read_as: p.title, ...(i > 1 && { state: "dismissed" as const, neverAnswered: i === 3 }) }));
  return blank("fortyPoints", "Acme Long", {
    expectations: EXPECTATIONS, files: [file("old", "demo", "first-try.mp4", { state: "removed" }), file("long", "demo", "whole-tour.mp4", { duration_s: 900 }), file("diagram1", "diagram", "how-it-works.png")], points: [...old, ...seen],
  });
}

/** One validation for every reason to wait (#377), and what went wrong behind the next step. */
export function everyWait(now: number): FakeValidation[] {
  const at = (minutes: number) => new Date(now + minutes * 60_000).toISOString();
  const logs = CONNECTED_ITEMS.filter((i) => i.proof.some((group) => group.includes("log"))).map((i) => i.id);
  const one = (id: string, product: string, over: Partial<FakeValidation>) => blank(id, product, { ...base, evidence: { ...PROVED }, ...over });
  const paused = (kind: Parameters<typeof work>[0], fileId: string | null, over: Partial<ValidationView["work"][number]> = {}) =>
    ({ ...work(kind, "waiting", fileId), waiting_for: "time" as const, error_code: "http_503", tries_again_at: at(5), ...over });
  const against = { "connected.uc.managed_tables": [noEvidence({ answer: "contradicts", file_id: "demo1", moments: [moment(73, "The save screen says External table.")] })] };
  const stuck = { evidence: { ...PROVED, ...against }, facts: yes("uses_sql", "writes_data") };
  const failed = logs.map((item_id, i) => ({ item_id, error_code: ["permission_denied", "statement_timeout", "http_500"][i % 3] }));
  return [
    ...everyWayOut(),
    fortyPoints(),
    // The first file was refused (#511)
    blank("refused", "Acme Clips", { expectations: EXPECTATIONS, track: "connected_isv", files: [file("bad", "demo", "acme-first-take.mov", { state: "rejected", reject_code: "no_duration", duration_s: null })] }),
    blank("refusedDiagram", "Acme Lines", { expectations: EXPECTATIONS, files: [base.files[0], file("bad", "diagram", "plan.pdf", { state: "rejected", reject_code: "pdf_locked" })], points: points("confirmed") }),
    // Nobody said whether the item applies, and a clip speaks against it (#455)
    one("question", "Acme Asked", { evidence: { ...PROVED, ...against } }),
    one("comparing", "Acme Compare", { work: [work("match_evidence", "running", "demo1")], comparison: { items_compared: 3, items_to_compare: 8 } }),
    one("behind", "Acme Behind", { work: [work("match_evidence", "running", "demo1")], comparison: { items_compared: 12, items_to_compare: 40 }, ...stuck }),
    one("paused", "Acme Pause", {
      work: [paused("match_evidence", "demo1")], comparison: { items_compared: 3, items_to_compare: 8 },
      code: "wait_for_checks", says: ["app", `Comparing your evidence ${PAUSED}`],
    }),
    one("pausedBehind", "Acme Later", { says: ["you", COULD_WAIT], work: [paused("read_diagram", "diagram1"), paused("log_check", null, { error_code: "no_running_warehouse" })], ...stuck }),
    one("noRows", "Acme Quiet", { work: [paused("log_check", null, { error_code: null, tries_again_at: at(24 * 60) })] }),
    one("grant", "Acme Access", {
      work: [{ ...work("log_check", "failed", null), error_code: "needs_grant", needs: GRANTS, failed_items: failed }],
      says: ["you", NOT_COMPARED],
    }),
    one("grantBehind", "Acme Ask", {
      work: [{ ...work("match_evidence", "failed", "demo1"), error_code: "needs_grant", needs: "Ask a workspace admin for access to the model acme-video-reader." }], ...stuck,
    }),
    one("unchecked", "Acme Logs", { work: [{ ...work("log_check", "done", null), failed_items: failed }] }),
    // Pending work is listed as well, and is no gap
    one("pending", "Acme Soon", { work: [work("match_evidence", "running", "demo1")], comparison: { items_compared: 3, items_to_compare: 40 }, notCompared: [{ source: "demo", file_id: "demo1", why: "It was not compared yet.", item_ids: logs }] }),
    { ...ready("gap", "Acme Gap"), notCompared: GAPS(logs), says: ["you", NOT_COMPARED] },
    one("gapBehind", "Acme Other", { notCompared: GAPS(logs), ...stuck, says: ["you", NOT_COMPARED] }),
    one("gapVain", "Acme Vain", { notCompared: GAPS(logs), ...stuck, checkNote: "Nothing changed since the last check, so checking again would give the same answers. Upload another file, correct a moment or change an answer first." }),
    { ...ready("gapPackage", "Acme Package"), notCompared: GAPS(logs) },
    // The words the evidence was compared with changed: before the package, and before an item to fix
    { ...ready("changed", "Acme Words"), says: ["you", CHANGED] },
    one("changedBehind", "Acme Reword", { ...stuck, says: ["you", CHANGED] }),
    // The logs have nothing for some items yet, and could not be searched for others
    one("logsPartly", "Acme Partly", { work: [paused("log_check", null, { error_code: null, tries_again_at: at(60), failed_items: failed })] }),
    one("signedOut", "Acme Away", {
      work: [{ ...work("match_evidence", "waiting", "demo1"), waiting_for: "owner" }],
      code: "wait_for_checks", says: ["you", "Your sign-in to Databricks has expired, so this is paused. Reload the page to go on."],
    }),
  ];
}

/** The demo's four points, one with the partner's words, and a fifth that they left out (#442). */
const answered = (): StoredPoint[] => {
  const [first, listed, ...rest] = points("confirmed").map((p) => ({ ...p, read_as: p.title }));
  return [first, { ...listed, title: "Lists only the tables the person picked", edited: true }, ...rest,
    { ...first, point_id: "p5", state: "dismissed", start_s: 83, title: "Shows a customer's name in the results", read_as: "Shows a customer's name in the results", evidence_text: null }];
};

/** Everything shown, with something in every part of the package. */
function ready(id: string, product: string): FakeValidation {
  return blank(id, product, {
      ...base, points: answered(),
      repo: "acme/reports", commit: "4f1c2a90b7de3318c05a6f2e9d714b8860aa3c55",
      files: [
        ...base.files, file("guide", "other", "setup-guide.pdf", { size_bytes: 2_100_000, media_type: "application/pdf" }),
        file("old", "demo", "first-try.mp4", { state: "removed" }),
      ],
      earlier: [{
        check_number: 1, source: "demo", file_id: "old", name: "first-try.mp4", sha256: hex("old"), commit_sha: null, why: REMOVED,
        items: [{ item_id: "connected.uc.managed_tables", title: "Writes to managed tables by default", must_pass: true, moments: [{ start_s: 73, end_s: 78 }] }],
      }],
      facts: Object.fromEntries(CONNECTED_FACTS.map((f) => [f.id, { value: false, reason: "The product does not do this.", at: AT }])),
      evidence: {
        ...Object.fromEntries(CONNECTED_ITEMS.filter((i) => i.proof.length).map((i) => [i.id, i.proof.map(([source]) => noEvidence({ source, file_id: source === "document" ? "guide" : source === "diagram" ? "diagram1" : "demo1" }))])),
        ...PROVED,
        "connected.uc.acceptable_use": [noEvidence({ source: "partner", words: "We keep table names only, and only while a person is signed in.\n\nSupplied by Dana, legal." })],
      },
  });
}

function approvedOne(): FakeValidation {
  const v = ready("approved", "Acme Alerts");
  v.approved = packageView(v).manifest_sha256;
  return v;
}

/** As `package.py` names it: ids only, directly in the outbox. */
const outboxPath = (v: FakeValidation) => `${VOLUMES.outbox_volume}/${hex(`${v.id}-c${v.cycle}`).slice(0, 32)}-${hex(v.id).slice(0, 32)}.zip`;

function sentOne(): FakeValidation {
  const v = ready("sent", "Acme Classic");
  v.sent = { ...packageView(v), state: "written", can_send: false, stops: ["already_sent"], approved_at: "2026-12-20T09:58:00Z", written_at: "2026-12-20T10:00:00Z", package_path: outboxPath(v), package_sha256: hex(ZIP) };
  v.sentAt = "2026-12-20T10:00:00Z";
  v.lastSent = 1;
  return v;
}

/** What stands for the zip in the outbox: these are the bytes that the fingerprint is of. */
export const ZIP = "the package that was sent";
const hex = (text: string) => [...sha256Bytes(new TextEncoder().encode(text))].map((b) => b.toString(16).padStart(2, "0")).join("");

const REMOVED = "The file was removed.";
const isGone = (v: FakeValidation, id: string | null) => v.files.some((f) => f.file_id === id && f.state === "removed");

/** `compared.no_longer_counts`: the evidence that `gone` picks is taken away, and what it said against an item is kept. */
function takeAway(v: FakeValidation, why: string, gone: (e: Evidence) => boolean) {
  for (const { item_id, title, must_pass, evidence } of validationView(v).items) {
    for (const e of evidence.filter((e) => gone(e) && e.answer === "contradicts")) {
      const from = v.files.find((f) => f.file_id === e.file_id);
      const entry = {
        check_number: e.from_check ?? v.cycle, source: e.source, file_id: e.file_id, name: from?.name ?? null, sha256: from ? hex(from.file_id) : null, commit_sha: e.source === "repo" ? (e.commit_sha ?? v.commit) : null, why,
      };
      const same = v.earlier.find((x) => JSON.stringify({ ...x, items: 0 }) === JSON.stringify({ ...entry, items: 0 }));
      const row = same ?? { ...entry, items: [] };
      if (!same) v.earlier.push(row);
      row.items.push({ item_id, title, must_pass, moments: e.moments.map(({ start_s, end_s }) => ({ start_s, end_s })) });
    }
  }
  v.evidence = Object.fromEntries(Object.entries(v.evidence).map(([id, all]) => [id, all.filter((e) => !gone(e))]));
}

const LOOK_FIRST: [NextStep["who"], string] = ["you", "One of your files seems to show a password or a token. Look at it, then approve the package."];
/** Before the words of any other step, as soon as the file was read (`_SEEN_EARLY`). */
const SEEN_EARLY = "One of your files seems to show a password or a token. Under Your files you see where. If it is real, make it invalid now. ";
/** `package.seen_secrets`: only of files that are in the package. */
const seenIn = (v: FakeValidation) => (v.seen ?? []).filter((s) => v.files.some((f) => f.file_id === s.file_id && f.state === "checked"));
const refuseSeen = (v: FakeValidation) =>
  seenIn(v).some((s) => !s.not_real) ? refuse(409, "secret_found", "Your file shows what looks like a token, so this package cannot be approved or sent.") : null;

/** `package.build_manifest`, as the screen gets it. */
function manifestOf(v: FakeValidation, view: ValidationView): Manifest {
  const gone = (id: string | null) => isGone(v, id);
  const files = (state: ValidationFile["state"]) =>
    v.files.filter((f) => f.kind !== "repo_bundle" && f.state === state)
      .map((f) => ({ file_id: f.file_id, kind: f.kind, name: f.name, size_bytes: f.size_bytes, sha256: hex(f.file_id) }));
  const silent = v.points.filter((p) => p.state === "proposed" && !gone(p.file_id));
  const manifest: Manifest = {
    partner_name: v.partner, product_name: v.product, track: v.track ?? "connected_isv", cycle_number: v.cycle, checklist: `${v.track}@1`,
    checklist_sha256: hex("checklist"), score: view.score, expectations: v.expectations ?? "", files: files("checked").map((f) => ({ ...f, contradicted: null, entry: `files/${f.file_id}-${f.name}` })),
    removed_files: files("removed").map((f) => ({ ...f, entry: null, contradicted: ["connected.uc.managed_tables"] })),
    points: v.points.filter((p) => p.state === "confirmed").map(({ title, detail, source, edited, read_as, file_id, start_s }) => ({
      title, detail, source, edited, read_as: edited ? read_as : null, file_id: gone(file_id) ? null : file_id, clip_withdrawn: gone(file_id), start_s,
    })),
    left_out_points: v.points.filter((p) => p.state === "dismissed" && p.source === "demo" && (!gone(p.file_id) || v.points.some((q) => q.state === "confirmed" && q.file_id === p.file_id)))
      .map(({ title, read_as, file_id, start_s, neverAnswered }) => ({
        title: read_as === null ? title : null, read_as, answered: !neverAnswered, file_id: gone(file_id) ? null : file_id, clip_withdrawn: gone(file_id), start_s,
      })),
    points_not_answered: silent.length ? silent.map(({ title, detail, file_id, start_s }) => ({ read_as: detail || title, file_id: file_id!, start_s })) : null,
    questions: v.questions.length ? v.questions.map(({ question_id: _, ...q }) => q) : null,
    not_real: seenIn(v).some((s) => s.not_real) ? seenIn(v).filter((s) => s.not_real).map(({ file_id, start_s, page, kinds }) => ({ file_id, start_s, page, kinds })) : null,
    facts: Object.entries(v.facts).map(([fact_id, f]) => ({ fact_id, value: f.value, reason: f.value ? null : f.reason })),
    items: view.items.map((i) => ({
      item_id: i.item_id, title: i.title, must_pass: i.must_pass, status: i.status, claim: i.evidence.find((e) => e.source === "partner")?.words ?? null,
      claim_from_check: i.evidence.find((e) => e.source === "partner")?.from_check ?? null,
      unanswered: i.status === "not_applicable" ? [] : i.applies_when.filter((f) => !(f in v.facts)),
      evidence: i.evidence.filter((e) => e.source !== "partner").map((e) => ({
        source: e.source, answer: e.answer, file_id: e.file_id, from_check: e.from_check, found_before_rewording: null, moments: e.moments.map(({ start_s, end_s }) => ({ start_s, end_s })),
      })),
    })),
    not_compared: v.notCompared, earlier_contradictions: structuredClone(v.earlier), commit_sha: v.commit, app_version: "0.1.0", format_version: "partyfact-package@1", validation_id: v.id, cycle_id: `${v.id}-c${v.cycle}`,
    origin: v.cycle > 1 ? "repeated" : "first", pages: null,
  };
  return { ...manifest, pages: { layout: 3, files: pagesOf(manifest).map((p) => ({ entry: p.entry, sha256: hex(p.html) })) } };
}

/** `readable.render`, in short: the server's own pages are longer. */
function pagesOf(m: Manifest): NonNullable<PackageView["pages"]> {
  const text = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const page = (title: string, body: string) => `<!doctype html><html lang="en"><title>${title}</title><body><h1>${text(m.product_name)}, by ${text(m.partner_name)}</h1><p>${body}</p></body></html>`;
  return [
    { entry: "read-first.html", html: page("Evidence", text(m.expectations)) },
    { entry: "app-results.html", html: page("The app's own results", `${m.score} of 100`) },
  ];
}

/** `readable.summary`, in short: the server's own has more rows. */
function summaryOf(m: Manifest): PackageView["summary"] {
  const must = (...statuses: string[]) => m.items.filter((i) => i.must_pass && statuses.includes(i.status)).map((i) => [{ text: i.title, kind: "name" as const }]);
  const line = (text: string, under: { text: string; kind: "name" }[][] = [], fold: string | null = null) => ({ parts: text ? [{ text, kind: "text" as const }] : [], under, fold });
  const off = must("not_applicable");
  const gaps = ([
    ["Something speaks against:", ["failed", "conflict"]],
    ["There is only the partner's word for:", ["claimed"]],
    ["There is something, but not every kind of proof that is asked for:", ["partly", "shown"]],
    ["The partner has not said yes to these, and the app found nothing that shows them:", ["open", "unclear"]],
    ["The app cannot check these, only Databricks can:", ["databricks"]],
  ] as const).map(([text, statuses]) => line(text, must(...statuses))).filter((l) => l.under.length > 0);
  return [
    { title: "To go through with the partner", lines: [...gaps, line(`${gaps.length > 0 ? "Every other item" : "Nothing. Every item"} has each kind of proof that is asked for, as the app counts it, or was taken off by a No.`)] },
    { title: "Must-haves taken off by a No", lines: off.length > 0 ? [line(`${off.length}, with nothing about them in the evidence.`), line("", off, "Each No with its reason")] : [line("None.")] },
    { title: "Not compared by the app", lines: [...(m.not_compared ?? []).map((n) => line(`${n.why} ${n.file_id ? m.files.find((f) => f.file_id === n.file_id)?.name : n.source}, with ${n.item_ids.length} items.`)), ...(m.not_compared?.length ? [] : [line("None.")])] },
    { title: "The checklist", lines: [line(`${m.checklist} is a draft. Its items can still change.`)] },
  ];
}

function packageView(v: FakeValidation): PackageView {
  if (v.sent) return v.sent;
  const view = validationView(v);
  const manifest = manifestOf(v, view);
  const sha = hex(JSON.stringify(manifest));
  const approved = isApproved(v, sha);
  return {
    state: approved ? "approved" : "draft", manifest, manifest_sha256: sha, can_send: view.can_send, stops: view.stops,
    approved_at: approved ? AT : null, written_at: null, package_path: null, package_sha256: null,
    approval_ended: approved ? null : v.ended ?? null, pages: pagesOf(manifest), seen_secrets: seenIn(v), summary: summaryOf(manifest),
  };
}
const isApproved = (v: FakeValidation, sha: string) => v.approved === sha;

function work(kind: ValidationView["work"][number]["kind"], state: ValidationView["work"][number]["state"], fileId: string | null) {
  return { work_id: `w-${kind}-${fileId}`, kind, state, waiting_for: null, file_id: fileId, error_code: null, needs: null, failed_items: null, tries_again_at: null, updated_at: AT };
}

const VOLUMES = { private_volume: "/Volumes/main/partyfact/uploads", outbox_volume: "/Volumes/main/partyfact/outbox", ready: true };

/** An install with nothing in it has not been told where files go yet. */
export const seedValidations = (list: FakeValidation[] = []): ValidationsWorld => ({
  settings: { private_volume: null, outbox_volume: null, warehouse_id: null, set_by_deploy: [], ready: false, ...(list.length ? VOLUMES : {}) },
  list, soon: false, refuseUpload: null, sendAnswers: null,
});

// --- What the server computes ------------------------------------------------------------------

function itemView(v: FakeValidation, i: FakeItem): ChecklistItem {
  const evidence = v.evidence[i.id] ?? [];
  const says = (answer: Evidence["answer"]) => new Set(evidence.filter((e) => e.answer === answer).map((e) => e.source));
  const supports = says("supports");
  const unmet = i.proof.filter((group) => !group.some((s) => supports.has(s)));
  const seen = [...supports].some((s) => s !== "partner");
  const status: ChecklistItem["status"] =
    i.when.some((f) => v.facts[f]?.value === false) ? "not_applicable"
    : i.who === "databricks" ? "databricks"
    : says("contradicts").size ? (seen ? "conflict" : "failed")
    : i.proof.length && !unmet.length ? "verified"
    : unmet.length < i.proof.length ? "partly"
    : seen ? "shown"
    : supports.has("partner") ? "claimed"
    : says("not_found").size ? "unclear"
    : "open";
  return {
    item_id: i.id, title: i.title, why: i.why, ask: i.ask, source_url: i.url, must_pass: i.must, who: i.who, status,
    by_word: supports.has("partner") && i.who !== "partner_confirms" && status !== "not_applicable" && status !== "databricks",
    applies_when: i.when, unmet, evidence,
  };
}

/** Some of `HEADINGS` in `unseen_words.py`, by how an id starts. */
const HEADINGS: readonly [RegExp, string][] = [
  [/^connected\.(oauth|uc\.least|genie_mcp\.per|guided|named|lakebase|jdbc)/, "How it signs in and connects"],
  [/^connected\.telemetry/, "How Databricks knows your product"],
  [/^connected\.(uc|ingest|iceberg)/, "What it does with data"],
  [/^connected\.(genie|guardrail)/, "Genie, AI agents and guardrails"],
  [/^connected\.(bi|transform|reverse_etl|orchestrate)/, "Reports, jobs and moving data"],
  [/^connected\.(catalog|observability|security|privacy)/, "Governance and monitoring"],
  [/./, "Recording, diagram and documents"],
];
const demosOf = (v: FakeValidation) => v.files.filter((f) => f.kind === "demo" && f.state === "checked").map((f) => f.file_id);

/** `record.unseen`, with the titles as its words. */
function unseenOf(v: FakeValidation, items: readonly ChecklistItem[], reading: boolean): NonNullable<ValidationView["unseen"]> {
  const looked = Object.values(v.evidence).some((all) => all.some((e) => e.source === "demo" && demosOf(v).includes(e.file_id!)));
  if (reading || v.sentAt || !looked || v.work.some((w) => w.file_id !== null && w.waiting_for !== null)) return [];
  const list = items.filter((i) => ["open", "unclear", "shown", "partly"].includes(i.status) && i.applies_when.every((f) => f in v.facts) && !i.evidence.some((e) => e.source === "partner" && e.answer === "supports"));
  const lines = list.map((i) => ({
    item_id: i.item_id, words: i.title, group: list.length > 5 ? HEADINGS.find(([id]) => id.test(i.item_id))![1] : null,
    left_out: i.item_id in (v.leftOut ?? {}) && demosOf(v).every((id) => v.leftOut![i.item_id].includes(id)),
  }));
  return [...new Set(lines.map((l) => l.group))].flatMap((group) => lines.filter((l) => l.group === group));
}

/** `record.digest_of`: the lines as they are read. */
const digestOf = (lines: NonNullable<ValidationView["unseen"]>) => hex(JSON.stringify(lines.map((l) => [l.item_id, l.words]))).slice(0, 16);

/** Not the steps about single items or moments: the contract still names them, and no server has them (#567). */
type Step = Exclude<NextStep["code"], "fix_item" | "prove_item" | "answer_question" | "answer_databricks" | "review_facts" | "confirm_points">;
const TEXT: Record<Step, [NextStep["who"], string]> = {
  describe_expectations: ["you", "Say in your own words what the integration should do."],
  upload_demo: ["you", "Upload a recording that shows the product working with Databricks."],
  upload_diagram: ["you", "Upload an architecture diagram of the integration."],
  wait_for_files: ["app", "Your files are being checked."],
  wait_for_demo: ["app", "Your demo is being read."],
  confirm_track: ["you", "Confirm the partner type. It decides which checklist applies."],
  wait_for_checks: ["app", "Your evidence is being compared with the checklist."],
  check_again: ["you", "Your file could not be checked. Check again. If that does not help, upload it again."],
  review_package: ["you", "Read exactly what will be sent, then approve it."],
  send_package: ["you", "Send the package you approved."],
  wait_for_databricks: ["you", "Your package was put in your outbox. Tell your Databricks partner contact that it is ready, if you have not yet."],
};

/** `next_step._comparing`: a check after the first owes a new look at the code and the logs (`compared.unfinished`). */
export const AGAIN = " again before you can approve the package.";

/** `_upload`: in place of the step's own words while a refused file is all there is. */
const REFUSED = {
  upload_demo: "Your recording could not be used. Upload another one that shows the product working with Databricks.",
  upload_diagram: "Your diagram could not be used. Upload another one of the integration's architecture.",
};
const TOLD = "You said that you told Databricks about your package. There is nothing more to do here for now.";

export function validationView(v: FakeValidation): ValidationView {
  const items = v.track ? (v.track === "connected_isv" ? CONNECTED_ITEMS : OTHER_ITEMS).map((i) => itemView(v, i)) : [];
  const counted = items.filter((i) => !["not_applicable", "databricks"].includes(i.status) && i.who !== "partner_confirms");
  const weight = (i: ChecklistItem) => (i.must_pass ? 3 : 1);
  const possible = counted.reduce((sum, i) => sum + weight(i) * 2, 0);
  const seen = (i: ChecklistItem) => (i.status === "verified" ? 2 : i.status === "partly" ? 1 : 0);
  const points = (of: (i: ChecklistItem) => number) => (possible ? Math.floor((100 * counted.reduce((sum, i) => sum + weight(i) * of(i), 0)) / possible) : 0);
  const [score_shown, score] = [points(seen), points((i) => Math.max(seen(i), i.by_word ? 1 : 0))];
  const has = (kind: FileKind, ...states: ValidationFile["state"][]) => v.files.some((f) => f.kind === kind && states.includes(f.state));
  const stops: ValidationView["stops"] = [];
  if (!v.track) stops.push("track_not_confirmed");
  if (!v.expectations) stops.push("expectations_not_confirmed");
  if (!has("demo", "checked")) stops.push("no_demo");
  if (!has("diagram", "checked")) stops.push("no_diagram");
  if (v.sentAt) stops.push("already_sent");
  // `compared.being_read`: what runs, or waits for a sign-in
  if (v.work.some((w) => w.kind !== "propose_track" && (w.state === "running" || w.state === "ready" || w.waiting_for === "owner"))) stops.push("still_checking");
  const [stage, worked]: [ValidationView["stage"], Step] =
    v.sentAt ? ["send", "wait_for_databricks"]
    : !v.expectations ? ["describe", "describe_expectations"]
    : !has("demo", "received", "checked") ? ["show", "upload_demo"]
    : !has("diagram", "received", "checked") ? ["show", "upload_diagram"]
    : !has("demo", "checked") || !has("diagram", "checked") ? ["show", "wait_for_files"]
    : v.work.some((w) => w.kind === "read_demo" && w.state === "running") ? ["show", "wait_for_demo"]
    : !v.track ? ["show", "confirm_track"]
    : stops.length ? ["review", "wait_for_checks"]
    : seenIn(v).some((s) => !s.not_real) ? ["review", "review_package"]
    : v.approved !== null && isApproved(v, hex(JSON.stringify(manifestOf(v, { items, score } as ValidationView)))) ? ["send", "send_package"]
    : ["review", "review_package"];
  const unseen = unseenOf(v, items, stops.includes("still_checking"));
  const code = v.code ?? worked;
  const asked = code === "review_package" && v.questions.some((q) => q.answer === null) ? " A question you copied in from Databricks has no answer yet." : "";
  const done = v.comparison && code === "wait_for_checks" ? ` ${v.comparison.items_compared} of ${v.comparison.items_to_compare} items done.` : "";
  const owes = code === "wait_for_checks" && v.cycle > 1 && v.work.some((w) => (w.kind === "repo_review" || w.kind === "log_check") && (w.state === "running" || w.state === "ready"));
  const words = owes ? TEXT[code][1].slice(0, -1) + AGAIN : TEXT[code][1];
  const refused = code === "upload_demo" || code === "upload_diagram" ? v.files.filter((f) => f.kind === code.slice(7) && f.state === "rejected").at(-1) : undefined;
  const look = code === "review_package" && seenIn(v).some((s) => !s.not_real);
  const [who, text] = v.says ?? (look ? LOOK_FIRST : refused ? ["you", REFUSED[code as keyof typeof REFUSED]] : code === "wait_for_databricks" && v.toldAt ? ["databricks", TOLD] : null) ?? [TEXT[code][0], words + done + asked];
  const facts = factViews(v);
  return {
    validation_id: v.id, partner_name: v.partner, product_name: v.product, created_at: v.createdAt, track: v.track, stage,
    next_step: { code, who, text: (!look && !v.sentAt && seenIn(v).some((s) => !s.not_real) ? SEEN_EARLY : "") + text, item_id: null, fact_id: null, question_id: null,
      refused_file: refused ? { file_id: refused.file_id, name: refused.name, reject_code: refused.reject_code, demo_limit_s: DEMO_LIMIT } : null },
    score, score_shown, score_by_word: score - score_shown, can_send: stops.length === 0, items_verified: counted.filter((i) => i.status === "verified").length, items_total: counted.length,
    cycle_number: v.cycle, sent_at: v.sentAt, track_confirmed_at: v.track ? AT : null, proposed_track: v.proposed?.[0] ?? null,
    proposed_track_reason: v.proposed?.[1] ?? null, expectations: v.expectations, expectations_confirmed_at: v.expectations ? AT : null,
    user_agent_product: v.userAgent, stops, comparison: v.comparison, not_compared: v.notCompared, check_note: v.checkNote,
    cycle: {
      cycle_id: `${v.id}-c${v.cycle}`, number: v.cycle, origin: v.cycle > 1 ? "repeated" : "first", is_open: !v.sentAt, started_at: AT, checklist: v.track ? `${v.track}@1` : null,
      checklist_status: v.track ? "draft" : null, checklist_changed: false, repo: v.repo, source_file_id: null, commit_sha: v.commit,
    },
    points: v.points.map(({ neverAnswered, ownLook, ...p }) => ({
      ...p, answered: p.state !== "proposed" && !neverAnswered, clip_withdrawn: isGone(v, p.file_id), own_look: p.state === "proposed" && ownLook === true,
    })),
    items, unseen, unseen_digest: digestOf(unseen), facts, questions: v.questions, last_sent_check: v.lastSent, files: v.files.map((f) => ({ ...f, seen_secrets: seenIn(v).filter((s) => s.file_id === f.file_id) })), demo_limit_s: DEMO_LIMIT, demo_left_s: demoLeft(v), work: v.work, alerts: v.alerts, package_path: v.sent?.package_path ?? null, package_sha256: v.sent?.package_sha256 ?? null, told_databricks_at: v.toldAt, outbox_leftover: v.leftover,
  };
}

function summaryView(v: FakeValidation): ValidationSummary {
  const { validation_id, partner_name, product_name, created_at, track, stage, next_step, score, score_shown, score_by_word, can_send, items_verified, items_total, cycle_number, sent_at } = validationView(v);
  return { validation_id, partner_name, product_name, created_at, track, stage, next_step, score, score_shown, score_by_word, can_send, items_verified, items_total, cycle_number, sent_at, open_alerts: v.alerts.length };
}

// --- The routes --------------------------------------------------------------------------------

const refuse = (status: number, code: string, message: string): Answer => ({ status, body: { detail: { code, message } } });
const SOON = refuse(503, "not_available_yet", "This part of the app is not available yet.");
const GONE = refuse(404, "not_found", "Nothing here has that id. Go back to your validations and open it again.");
const VOLUME = /^\/Volumes(\/[A-Za-z0-9_-]+){3}$/;

type Route = [method: string, pattern: RegExp, handle: (m: RegExpMatchArray, body: Body, query: URLSearchParams) => Answer];

/** `_start_again` in `record.py`: all that counts comes along, and the code and the logs are looked at again first; with `everything` the files too. */
function startAgain(v: FakeValidation, everything = false) {
  const has = (source: Evidence["source"]) => Object.values(v.evidence).some((all) => all.some((e) => e.source === source));
  const again = [...(everything ? [work("match_evidence", "running", "demo1")] : []), ...(v.repo ? [work("repo_review", "running", null)] : []), ...(has("log") ? [work("log_check", "running", null)] : [])];
  const evidence = Object.fromEntries(Object.entries(v.evidence).map(([id, all]) => [id, all.map((e) => ({ ...e, from_check: e.from_check ?? v.cycle }))]));
  Object.assign(v, {
    cycle: v.cycle + 1, questions: v.sentAt ? [] : v.questions, sentAt: null, toldAt: null, sent: null, approved: null, commit: null, evidence, work: again,
    files: v.files.filter((f) => f.state === "checked"), points: v.points.filter((p) => p.state === "confirmed" || p.source === "demo"),
  });
}

/** `changed` tells the open streams, as `_validation_signals.changed` does after each write. */
export function validationRoutes(world: ValidationsWorld, changed: (id: string) => void, nextId: (prefix: string) => string): Route[] {
  const on = (path: string) => new RegExp(`^/api/validations/([^/]+)${path}$`);
  const write = (change: (v: FakeValidation, m: RegExpMatchArray, body: Body, query: URLSearchParams) => Answer | void, status = 200) =>
    (m: RegExpMatchArray, body: Body, query: URLSearchParams): Answer => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      if (!v) return GONE;
      if (v.sentAt) return refuse(409, "no_open_cycle", "A package of this check is already in your outbox. Start a new check to change anything.");
      const refused = change(v, m, body, query);
      if (refused) return refused;
      changed(v.id);
      return { status, body: validationView(v) };
    };
  return [
    ["GET", /^\/api\/validations\/settings$/, () => ({ status: 200, body: world.settings })],
    [
      "PUT",
      /^\/api\/validations\/settings$/,
      (_m, body) => {
        const paths = [String(body.private_volume), String(body.outbox_volume)].map((p) => p.toLowerCase().replace("/volumes/", "/Volumes/"));
        if (!paths.every((p) => VOLUME.test(p))) return refuse(422, "bad_volume_path", "Write the volume as /Volumes/<catalog>/<schema>/<volume>.");
        if (paths[0] === paths[1]) return refuse(422, "same_volume", "The private volume and the outbox must be two different volumes.");
        world.settings = { ...world.settings, private_volume: paths[0], outbox_volume: paths[1], warehouse_id: (body.warehouse_id as string) ?? null, ready: true };
        return { status: 200, body: world.settings };
      },
    ],
    ["GET", /^\/api\/validations$/, () => ({ status: 200, body: { validations: world.list.map(summaryView) } })],
    [
      "POST",
      /^\/api\/validations$/,
      (_m, body) => {
        const [partner, product] = [String(body.partner_name ?? "").trim(), String(body.product_name ?? "").trim()];
        if (!partner) return refuse(422, "partner_name_empty", "The partner name is empty. Fill it in and try again.");
        if (world.list.some((v) => v.partner === partner && v.product === product && v.track === null))
          return refuse(409, "validation_exists", "There is already a validation for this product and partner type. Open that one.");
        const v = blank(nextId("val"), product, { partner });
        world.list.unshift(v);
        return { status: 201, body: validationView(v) };
      },
    ],
    ["GET", on(""), (m) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      return v ? { status: 200, body: validationView(v) } : GONE;
    }],
    ["GET", on("/interview"), (m) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      return v ? { status: 200, body: interviewView(v, hex) } : GONE;
    }],
    ["GET", on("/recording-plan"), (m) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      return v ? { status: 200, body: planView(v, validationView(v).items) } : GONE;
    }],
    // Also after a send: nothing counts before the press
    ["PUT", on("/interview"), (m, body) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      const refused = v && saveCard(v, body, hex);
      if (!v || refused) return refused ? refuse(...refused) : GONE;
      changed(v.id);
      return { status: 200, body: interviewView(v, hex) };
    }],
    ["POST", on("/interview/confirm"), (m, body) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      if (!v) return GONE;
      if (v.sentAt && body.new_check !== true) return refuse(409, "no_open_cycle", "A package of this check is already in your outbox. Start a new check to change anything.");
      const refused = numbered(v, () => confirmCard(v, body.digest, hex));
      if (refused) return refuse(...refused);
      if (v.sentAt) startAgain(v);
      changed(v.id);
      return { status: 200, body: validationView(v) };
    }],
    ["PUT", on("/expectations"), write((v, _m, body) => {
      if (!String(body.text ?? "").trim()) return refuse(422, "expectations_empty", "The description is empty. Fill it in and try again.");
      v.expectations = String(body.text).trim();
    })],
    ["PUT", on("/track"), write((v, _m, body) => numbered(v, () => void (v.track = body.track as FakeValidation["track"])))],
    ["PUT", on("/user-agent"), write((v, _m, body) => {
      if (!/^[A-Za-z0-9._-]{1,128}$/.test(String(body.product)))
        return refuse(422, "bad_user_agent", "Use up to 128 letters, digits, dots, dashes or underscores, without a version.");
      v.userAgent = String(body.product);
    })],
    ["PUT", on("/facts/([^/]+)"), write((v, m, body) => {
      if (body.value === false && !String(body.reason ?? "").trim())
        return refuse(422, "reason_needed", "Say why this does not apply. The partner engineer will read it.");
      numbered(v, () => void (v.facts[m[2]] = { value: body.value === true, reason: (body.reason as string) ?? null, at: AT }));
    })],
    ["POST", on("/points"), write((v, _m, body) => {
      v.points.push({
        point_id: nextId("p"), title: String(body.title), detail: (body.detail as string) ?? null, source: "partner", state: "confirmed",
        file_id: (body.file_id as string) ?? null, start_s: (body.start_s as number) ?? null, evidence_text: null, edited: false, read_as: null,
      });
    }, 201)],
    ["PUT", on("/points"), write((v, _m, body) => {
      const ids = body.point_ids as string[];
      const named = v.points.filter((p) => ids.includes(p.point_id));
      const back = body.state === "proposed";
      const stand = named.filter((p) => (back ? p.source === "demo" && p.state === "confirmed" && !p.edited && !isGone(v, p.file_id) : p.state === "proposed"));
      if (back ? stand.length === 0 : stand.length !== ids.length)
        return refuse(409, "points_changed", "Some of these moments changed or were answered since you saw them, so nothing was saved. Look at the list again.");
      if (!back && stand.some((p) => p.ownLook))
        return refuse(409, "point_needs_look", "One of these moments shows what looks like a password or a token, so nothing was saved. Answer that one by itself.");
      for (const p of stand) Object.assign(p, back ? { state: "proposed", read_as: null } : { state: "confirmed", read_as: p.detail || p.title });
    })],
    // As the server does it (#567): the partner's own words or point come back as theirs, the reader's words with no answer
    ["POST", on("/points/([^/]+)/back"), write((v, m) => {
      const point = v.points.find((p) => p.point_id === m[2]);
      if (!point) return GONE;
      if (point.state !== "dismissed" || (point.source === "demo" && point.edited === null))
        return refuse(409, "points_changed", "This moment changed since you saw it, so nothing was saved. Look at the list again.");
      if (point.source === "partner" || point.edited) point.state = "confirmed";
      else Object.assign(point, { state: "proposed", title: point.read_as ?? point.title, read_as: null, edited: false });
    })],
    ["PUT", on("/points/([^/]+)"), write((v, m, body) => {
      const point = v.points.find((p) => p.point_id === m[2]);
      if (!point) return GONE;
      if (point.source === "demo" && point.state === "proposed") point.read_as = point.detail || point.title;
      point.state = body.state as Point["state"];
      point.neverAnswered = false;
      if (typeof body.title === "string") {
        point.title = body.title.trim();
        point.detail = typeof body.detail === "string" ? body.detail.trim() : null;
      }
      if (point.source === "demo" && point.edited !== null) point.edited = (point.detail || point.title) !== point.read_as;
    })],
    ["PUT", on("/source"), write((v, _m, body) => {
      if (!/^(https:\/\/github\.com\/)?[\w.-]+\/[\w.-]+$/.test(String(body.repo)))
        return refuse(422, "bad_repo", "Give a public GitHub repository, such as owner/name.");
      const repo = String(body.repo).replace("https://github.com/", "");
      if (repo === v.repo)
        return refuse(409, "source_unchanged", 'This code is saved already, so nothing changed, and newer commits are not looked at. To have your newest code read, choose "Check my latest code". It starts a new check.');
      takeAway(v, "That code is no longer the code under review.", (e) => e.source === "repo");
      Object.assign(v, { repo, commit: null });
    })],
    ["POST", on("/items/([^/]+)/claim"), write((v, m, body) => {
      v.evidence[m[2]] = [...(v.evidence[m[2]] ?? []).filter((e) => e.source !== "partner"), noEvidence({ source: "partner", words: String(body.words) })];
    })],
    ["POST", on("/claims"), write((v, _m, body) => {
      const [listed, left] = [body.listed as string[], body.left_out as string[]];
      const lines = validationView(v).unseen!;
      const named = new Set([...listed, ...left]);
      if (body.digest !== digestOf(lines) || named.size !== listed.length + left.length || named.size !== lines.length || !lines.every((l) => named.has(l.item_id)))
        return refuse(409, "draft_changed", "This list changed since you saw it, so nothing was saved. Look at the list again.");
      for (const { item_id, words } of lines) {
        if (listed.includes(item_id)) v.evidence[item_id] = [...(v.evidence[item_id] ?? []), noEvidence({ source: "partner", words: `Confirmed in the list after the demo, 2026-12-29: "${words}"` })];
        else v.leftOut = { ...v.leftOut, [item_id]: demosOf(v) };
      }
    })],
    ["POST", on("/alerts/(\\d+)/seen"), write((v, m) => void (v.alerts = v.alerts.filter((a) => a.alert_id !== Number(m[2]))))],
    ["POST", on("/check"), write((v) => (world.soon ? SOON : void v.work.push(work("match_evidence", "running", "demo1"))))],
    ["POST", on("/files"), write((v, _m, _body, query) => {
      if (world.soon) return SOON;
      const name = query.get("name") ?? "";
      if (world.refuseUpload?.name === name) return refuse(world.refuseUpload.status, world.refuseUpload.code, world.refuseUpload.message);
      const kind = query.get("kind") as FileKind;
      if (/\.(mp4|mov|webm)$/i.test(name) && demoLeft(v) === 0)
        return refuse(409, "no_demo_time_left", "Your recordings may be 15 minutes long together, and they are. Remove one to make room for another.");
      const id = nextId("file");
      v.files.push(file(id, kind, name, { state: "received", duration_s: null }));
      v.work.push(work("check_file", "running", id));
    }, 201)],
    ["POST", on("/cycles"), (m, _body, query) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      if (!v) return GONE;
      if (!v.track) return refuse(409, "track_not_confirmed", "Confirm the partner type first.");
      startAgain(v, query.get("everything") === "true");
      changed(v.id);
      return { status: 201, body: validationView(v) };
    }],
    ["POST", on("/questions"), (m, body) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      if (!v) return GONE;
      if (v.lastSent === null) return refuse(409, "nothing_sent", "Nothing was sent yet, so there is nothing for Databricks to ask about. Send your package first.");
      const asked = body.questions as { words: string; item_id: string | null }[];
      if (asked.some((q) => !q.words.trim())) return refuse(422, "question_empty", "The question is empty. Fill it in and try again.");
      if (v.sentAt) startAgain(v);
      const titles = new Map(validationView(v).items.map((i) => [i.item_id, i.title]));
      for (const q of asked) v.questions.push({ question_id: nextId("q"), item_id: q.item_id, title: q.item_id && (titles.get(q.item_id) ?? null), words: q.words.trim(), answer: null, after_check: v.lastSent });
      changed(v.id);
      return { status: 201, body: validationView(v) };
    }],
    ["PUT", on("/questions/([^/]+)"), write((v, m, body) => {
      if (!v.questions.some((q) => q.question_id === m[2])) return GONE;
      v.questions = v.questions.map((q) => (q.question_id === m[2] ? { ...q, answer: String(body.answer).trim() } : q));
    })],
    ["DELETE", on("/questions/([^/]+)"), write((v, m) => void (v.questions = v.questions.filter((q) => q.question_id !== m[2])))],
    ["PUT", on("/told"), (m, body) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      if (!v) return GONE;
      if (!v.sentAt || v.cycle !== body.check) return refuse(409, "not_the_last_sent", "This page is not about the last package that was put in your outbox. Reload it.");
      v.toldAt = body.told ? (v.toldAt ?? AT) : null;
      changed(v.id);
      return { status: 200, body: validationView(v) };
    }],
    ["GET", on("/package"), (m) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      return !v ? GONE : world.soon ? SOON : { status: 200, body: packageView(v) };
    }],
    ["PUT", on("/package/seen-secret"), write((v, _m, body) => {
      const here = (s: SeenSecret) => s.file_id === body.file_id && s.start_s === body.start_s && s.page === body.page;
      if (!seenIn(v).some(here)) return GONE;
      v.seen = v.seen!.map((s) => (here(s) ? { ...s, not_real: body.not_real === true } : s));
      changed(v.id);
      return { status: 200, body: packageView(v) };
    })],
    ["POST", on("/package/approve"), write((v, _m, body) => {
      const now = packageView(v);
      if (now.manifest_sha256 !== body.manifest_sha256)
        return refuse(409, "package_changed", "Something changed since the package was approved. Review it and approve it again.");
      const secret = refuseSeen(v);
      if (secret) return secret;
      v.approved = now.manifest_sha256;
      changed(v.id);
      return { status: 200, body: packageView(v) };
    })],
    ["POST", on("/package/send"), (m, body) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      if (!v) return GONE;
      if (v.sent && v.sent.manifest_sha256 !== body.manifest_sha256) return refuse(409, "no_open_cycle", "A package of this check is already in your outbox. Start a new check to change anything.");
      if (v.sent) return { status: 200, body: v.sent };
      const told = world.sendAnswers;
      world.sendAnswers = null;
      const now = packageView(v);
      if (!told && now.manifest_sha256 !== body.manifest_sha256)
        return refuse(409, "package_changed", "Something changed since the package was approved. Review it and approve it again.");
      if (!told && now.state !== "approved") return refuse(409, "not_approved", "Review the package and approve it before you send it.");
      const secret = told ? null : refuseSeen(v);
      if (secret) return secret;
      if (!told || told.anyway) {
        v.sent = { ...now, seen_secrets: null, state: "written", can_send: false, stops: ["already_sent"], written_at: AT, package_path: outboxPath(v), package_sha256: hex(ZIP) };
        v.sentAt = AT;
        v.lastSent = v.cycle;
        changed(v.id);
      }
      if (told) return { status: told.status, body: { detail: { code: told.code, message: told.message, ...(told.stops ? { stops: told.stops } : {}) } } };
      return { status: 200, body: v.sent };
    }],
    ["GET", on("/package/content"), (m, _body, query) => {
      const v = world.list.find((x) => x.id === decodeURIComponent(m[1]));
      if (!v) return GONE;
      if (!v.sent) return refuse(409, "nothing_to_download", "No package of this check is in your outbox, so there is nothing to download. Reload the page.");
      if (query.get("sha256") !== v.sent.package_sha256) return refuse(409, "not_the_last_sent", "This page is not about the last package that was put in your outbox. Reload it.");
      return { status: 200, zip: ZIP };
    }],
    ["DELETE", on("/files/([^/]+)"), write((v, m) => {
      const found = v.files.find((f) => f.file_id === m[2]);
      if (!found) return GONE;
      takeAway(v, REMOVED, (e) => e.file_id === found.file_id);
      v.files = v.files.map((f) => (f === found ? { ...f, state: "removed" } : f)); // the seeds share their files
      for (const p of v.points) if (p.file_id === found.file_id && p.state === "proposed") Object.assign(p, { state: "dismissed", neverAnswered: true, read_as: p.detail || p.title });
    })],
  ];
}

/** One pass of the background runner: check what arrived, then read a new demo, then compare. */
export function stepValidations(world: ValidationsWorld, changed: (id: string) => void) {
  for (const v of world.list) {
    if (v.id === "reading") continue; // stays on screen
    if (v.comparison && v.work.some((w) => w.state === "running")) {
      const { items_compared: done, items_to_compare: total } = v.comparison;
      v.comparison = done + 1 < total ? { items_compared: done + 1, items_to_compare: total } : null;
      changed(v.id);
      if (v.comparison) continue;
    }
    const running = v.work.filter((w) => w.state === "running");
    for (const w of running) {
      w.state = "done";
      const found = v.files.find((f) => f.file_id === w.file_id);
      if (w.kind === "check_file" && found?.state === "received") {
        found.state = "checked";
        if (found.kind === "demo") {
          found.duration_s = DEMO_SECONDS;
          v.work.push(work("read_demo", "running", found.file_id));
        }
      } else if (w.kind === "repo_review" && v.cycle > 1) {
        // The partner pushed a fix since: there is a newer commit, and nothing in it speaks against anything
        takeAway(v, "That code is no longer the code under review.", (e) => e.source === "repo");
        v.commit = hex(`${v.id}-${v.cycle}`).slice(0, 40);
      } else if ((w.kind === "log_check" || w.kind === "match_evidence") && v.cycle > 1) {
        const looked = w.kind === "log_check" ? ["log"] : ["demo", "diagram", "document"];
        v.evidence = Object.fromEntries(Object.entries(v.evidence).map(([id, all]) => [id, all.map((e) => (looked.includes(e.source) ? { ...e, from_check: null } : e))]));
      } else if (w.kind === "read_demo" && found) {
        v.points.push(...points("proposed").map((p) => ({ ...p, point_id: `${found.file_id}-${p.point_id}`, file_id: found.file_id })));
      }
    }
    if (running.length) changed(v.id);
  }
}
