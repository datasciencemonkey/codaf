import { enc, record, type Http } from "./http";
import type { components } from "./schema";
import type { SessionApi } from "./session";
import { ApiError } from "./views";

/**
 * Partner validations (#374, #379): `/api/validations*`, typed from the contract. Every write
 * answers with the validation as it stands after it. A refusal is an `ApiError` with the
 * server's own words and its stable `code`.
 */
type Schemas = components["schemas"];

export type ValidationSummary = Schemas["ValidationSummaryView"];
export type ValidationView = Schemas["ValidationView"];
export type ValidationStage = ValidationView["stage"];
export type NextStep = Schemas["NextStepView"];
export type ChecklistItem = Schemas["ChecklistItemView"];
export type ItemStatus = ChecklistItem["status"];
export type Evidence = Schemas["EvidenceView"];
export type ProofSource = ChecklistItem["unmet"][number][number];
export type Fact = Schemas["FactView"];
export type Point = Schemas["PointView"];
export type ValidationFile = Schemas["FileView"];
export type FileKind = ValidationFile["kind"];
export type PartnerType = NonNullable<ValidationView["track"]>;
export type CopiedQuestion = Schemas["CopiedQuestionView"];
export type Manifest = Schemas["PackageManifestView"];
export type PackageView = Schemas["PackageView"];
/** A place in a file that a reader wrote down and that reads like a password or a token (#510). */
export type SeenSecret = Schemas["SeenSecretView"];
/** One line of "We did not see these in your demo" (#567). */
export type UnseenLine = NonNullable<ValidationView["unseen"]>[number];
/** The card of the interview (#568): what the partner accepts with one press. */
export type InterviewCard = Schemas["InterviewView"];
export type InterviewLine = Schemas["InterviewLineView"];
export type InterviewChoice = NonNullable<Schemas["InterviewCardBody"]["choices"]>[string];
/** The partner's demo script (#568), made from what they accepted. No plan and no `full_checklist`: they accepted nothing yet. */
export type RecordingPlan = Schemas["RecordingPlanView"];
export type RecordingScript = Schemas["RecordingScriptView"];
export type RecordingLine = Schemas["RecordingLineView"];
export type NotCompared = NonNullable<ValidationView["not_compared"]>[number];
export type Work = ValidationView["work"][number];
export type Stop = ValidationView["stops"][number];
export type ValidationSettings = Schemas["ValidationSettingsView"];

/** What the server says for a part of the app that is still to come. */
export const NOT_READY = "not_available_yet";

/** Refused, because this code is the one that is reviewed already. */
export const SAME_SOURCE = "source_unchanged";

/** Refused, because another card is there now than the one that was on screen. */
export const CARD_CHANGED = "card_changed";

/** Refused, because another package of this check already went out. */
export const ALREADY_SENT = "no_open_cycle";

export interface ValidationsApi {
  list(): Promise<ValidationSummary[]>;
  get(id: string): Promise<ValidationView>;
  create(body: { partner_name: string; product_name: string }): Promise<ValidationView>;
  getSettings(): Promise<ValidationSettings>;
  putSettings(body: Schemas["ValidationSettingsBody"]): Promise<ValidationSettings>;
  setExpectations(id: string, text: string): Promise<ValidationView>;
  setUserAgent(id: string, product: string): Promise<ValidationView>;
  getInterview(id: string): Promise<InterviewCard>;
  /** Counts for nothing until it is confirmed. Refused (`card_changed`) unless `digest` is of the card as it is now. */
  saveInterview(id: string, body: Schemas["InterviewCardBody"]): Promise<InterviewCard>;
  /** The partner accepts the card with this digest: all of it is stored, or nothing (`card_changed`). The same press again changes nothing. */
  confirmInterview(id: string, body: Schemas["InterviewConfirmBody"]): Promise<ValidationView>;
  getRecordingPlan(id: string): Promise<RecordingPlan>;
  /** A no needs a reason. */
  setFact(id: string, factId: string, value: boolean, reason?: string): Promise<ValidationView>;
  addPoint(id: string, body: Schemas["PointBody"]): Promise<ValidationView>;
  answerPoint(id: string, pointId: string, body: Schemas["PointAnswerBody"]): Promise<ValidationView>;
  /** Takes back a "left out": what the server knows was there before comes back, never a yes that nobody gave (#567). */
  putBackPoint(id: string, pointId: string): Promise<ValidationView>;
  /** All of them or none. `proposed` takes a confirmation back. */
  answerPoints(id: string, body: Schemas["PointAnswersBody"]): Promise<ValidationView>;
  setRepo(id: string, repo: string): Promise<ValidationView>;
  claim(id: string, itemId: string, words: string): Promise<ValidationView>;
  /** One yes to the lines of `unseen`. Both together have to be the whole list, with the digest of what was on screen, or nothing is saved (`draft_changed`). */
  claimAll(id: string, body: Schemas["ClaimsBody"]): Promise<ValidationView>;
  check(id: string): Promise<ValidationView>;
  markAlertSeen(id: string, alertId: number): Promise<ValidationView>;
  /** A new round of checking: all stays, and only what changed is compared again, unless `everything` is. */
  startNewCheck(id: string, everything?: boolean): Promise<ValidationView>;
  /** What Databricks asked, as the partner copied it in: opens the next check, or adds to the open one. */
  addQuestions(id: string, questions: { words: string; item_id: string | null }[]): Promise<ValidationView>;
  answerQuestion(id: string, questionId: string, answer: string): Promise<ValidationView>;
  removeQuestion(id: string, questionId: string): Promise<ValidationView>;
  /** The partner's own word that they told Databricks of the package that this check sent, or that they did not. */
  setTold(id: string, check: number, told: boolean): Promise<ValidationView>;
  /** The package as it would be sent now; after sending, the one that was sent. */
  getPackage(id: string): Promise<PackageView>;
  /** The partner looked at one place, and says that it is not a real one, or takes that back. */
  answerSeenSecret(id: string, seen: SeenSecret, notReal: boolean): Promise<PackageView>;
  /** Approves the package with this hash, and is refused if it is no longer the same. */
  approvePackage(id: string, manifestSha256: string): Promise<PackageView>;
  /**
   * Sends the approved package if it has this hash, and is refused if it is no longer the same.
   * Can take minutes. Sending the same package again changes nothing.
   */
  sendPackage(id: string, manifestSha256: string): Promise<PackageView>;
  /**
   * The file that was sent, checked by the server before its first byte. `sha256` is the fingerprint on the screen: it is
   * refused if another package was sent since. Can take minutes.
   */
  downloadPackage(id: string, sha256: string): Promise<Blob>;
  /** `onProgress` hears 0 to 1. Aborting `signal` stops the upload. */
  upload(
    id: string,
    kind: FileKind,
    file: File,
    opts?: { onProgress?: (part: number) => void; signal?: AbortSignal }
  ): Promise<ValidationView>;
  removeFile(id: string, fileId: string): Promise<ValidationView>;
  /** Where a `<video>` plays an uploaded file from. */
  fileUrl(id: string, fileId: string): string;
  /** `GET .../stream`: a `changed` event on connecting and on every change after that. */
  openStream(id: string): EventSource | null;
}

/** The server takes up to 5 minutes to check the largest package, and up to 30 to send it. */
const DOWNLOAD_MS = 36 * 60_000;
const NOT_THROUGH = "The download did not get through. A large package takes a while to check, so try again in a few minutes.";
const UNREACHABLE = "Couldn't reach PartyFact. Try again.";

/** The server's refusal, `{"detail": {code, message}}`, or a plain `detail` from the middleware. */
async function refusal(resp: Response): Promise<ApiError> {
  const detail = record(await resp.json().catch(() => null))?.detail;
  const said = record(detail);
  if (typeof said?.message === "string") {
    const stops = Array.isArray(said.stops) ? said.stops.filter((s): s is string => typeof s === "string") : [];
    return new ApiError(resp.status, said.message, String(said.code ?? ""), stops);
  }
  const words = typeof detail === "string" ? detail : resp.status >= 500 ? UNREACHABLE : "That didn't work. Try again.";
  return new ApiError(resp.status, words);
}

async function accepted(asked: Promise<Response>): Promise<Response> {
  let resp: Response;
  try {
    resp = await asked;
  } catch (err) {
    if (err instanceof ApiError || (err as Error)?.name === "AbortError") throw err;
    throw new ApiError(0, UNREACHABLE, "network");
  }
  if (!resp.ok) throw await refusal(resp);
  return resp;
}

async function answer<T>(asked: Promise<Response>): Promise<T> {
  const resp = await accepted(asked);
  const body: unknown = await resp.json().catch(() => null);
  if (record(body) === null) throw new ApiError(resp.status, UNREACHABLE, "bad_body");
  return body as T;
}

/** A whole zip, or an error: a sign-in page or half a file must never be saved as the package. */
async function zip(asked: Promise<Response>): Promise<Blob> {
  const resp = await accepted(asked).catch((err: unknown) => {
    // Not the server's own words: the line broke, or a proxy gave up while the server may still be reading
    if (err instanceof ApiError && (err.status === 0 || (err.status >= 500 && !err.code))) throw new ApiError(err.status, NOT_THROUGH, "network");
    throw err;
  });
  if (resp.headers.get("Content-Type") !== "application/zip") throw new ApiError(resp.status, UNREACHABLE, "bad_body");
  const size = resp.headers.get("Content-Length");
  const file = await resp.blob().catch(() => null);
  if (!file || (size !== null && Number(size) !== file.size)) throw new ApiError(0, "The download stopped before its end. Try again.", "network");
  return file;
}

export function createValidationsApi(http: Http, session: SessionApi): ValidationsApi {
  // Read once, before the first write. `http` swaps in a newer one if the server restarts (#336)
  let token: string | null = null;
  const csrf = async () => {
    token ??= (await session.me().then((me) => (me.ok ? me.data?.csrfToken : null))) || null;
    return token ?? "";
  };
  const read = <T>(path: string) => answer<T>(http.get(path));
  const write = <T = ValidationView>(method: "POST" | "PUT" | "DELETE", path: string, body?: unknown) =>
    answer<T>(csrf().then((t) => http.send(method, path, t, body)));
  const at = (id: string, rest = "") => `/api/validations/${enc(id)}${rest}`;

  return {
    list: () => read<Schemas["ValidationsView"]>("/api/validations").then((v) => v.validations),
    get: (id) => read(at(id)),
    create: (body) => write("POST", "/api/validations", body),
    getSettings: () => read("/api/validations/settings"),
    putSettings: (body) => write("PUT", "/api/validations/settings", body),
    setExpectations: (id, text) => write("PUT", at(id, "/expectations"), { text }),
    setUserAgent: (id, product) => write("PUT", at(id, "/user-agent"), { product }),
    getInterview: (id) => read(at(id, "/interview")),
    saveInterview: (id, body) => write("PUT", at(id, "/interview"), body),
    confirmInterview: (id, body) => write("POST", at(id, "/interview/confirm"), body),
    getRecordingPlan: (id) => read(at(id, "/recording-plan")),
    setFact: (id, factId, value, reason) => write("PUT", at(id, `/facts/${enc(factId)}`), { value, reason: reason ?? null }),
    addPoint: (id, body) => write("POST", at(id, "/points"), body),
    answerPoint: (id, pointId, body) => write("PUT", at(id, `/points/${enc(pointId)}`), body),
    putBackPoint: (id, pointId) => write("POST", at(id, `/points/${enc(pointId)}/back`)),
    answerPoints: (id, body) => write("PUT", at(id, "/points"), body),
    setRepo: (id, repo) => write("PUT", at(id, "/source"), { repo }),
    claim: (id, itemId, words) => write("POST", at(id, `/items/${enc(itemId)}/claim`), { words }),
    claimAll: (id, body) => write("POST", at(id, "/claims"), body),
    check: (id) => write("POST", at(id, "/check")),
    markAlertSeen: (id, alertId) => write("POST", at(id, `/alerts/${alertId}/seen`)),
    startNewCheck: (id, everything = false) => write("POST", at(id, `/cycles${everything ? "?everything=true" : ""}`)),
    addQuestions: (id, questions) => write("POST", at(id, "/questions"), { questions }),
    answerQuestion: (id, questionId, answer) => write("PUT", at(id, `/questions/${enc(questionId)}`), { answer }),
    removeQuestion: (id, questionId) => write("DELETE", at(id, `/questions/${enc(questionId)}`)),
    setTold: (id, check, told) => write("PUT", at(id, "/told"), { check, told }),
    getPackage: (id) => read(at(id, "/package")),
    answerSeenSecret: (id, { file_id, start_s, page, kinds }, notReal) => write("PUT", at(id, "/package/seen-secret"), { file_id, start_s, page, kinds, not_real: notReal }),
    approvePackage: (id, manifestSha256) => write("POST", at(id, "/package/approve"), { manifest_sha256: manifestSha256 }),
    sendPackage: (id, manifestSha256) => write("POST", at(id, "/package/send"), { manifest_sha256: manifestSha256 }),
    downloadPackage: (id, sha256) => zip(http.get(at(id, `/package/content?sha256=${enc(sha256)}`), DOWNLOAD_MS)),
    upload: (id, kind, file, { onProgress, signal } = {}) =>
      answer(
        csrf().then((t) =>
          http.upload(at(id, `/files?${new URLSearchParams({ kind, name: file.name })}`), t, file, {
            signal,
            onSent: (bytes) => onProgress?.(file.size ? Math.min(1, bytes / file.size) : 1),
          })
        )
      ),
    removeFile: (id, fileId) => write("DELETE", at(id, `/files/${enc(fileId)}`)),
    fileUrl: (id, fileId) => at(id, `/files/${enc(fileId)}/content`),
    openStream: (id) => http.stream(at(id, "/stream")),
  };
}
