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
export type ValidationView = Omit<Schemas["ValidationView"], "items"> & {
  items: ChecklistItem[];
  /** A package that a failed send may have left in the outbox, and that is no longer the approved one. */
  outbox_leftover?: string | null;
};
export type ValidationStage = ValidationView["stage"];
export type NextStep = Schemas["NextStepView"];
export type ChecklistItem = Omit<Schemas["ChecklistItemView"], "evidence"> & { evidence: Evidence[] };
export type ItemStatus = ChecklistItem["status"];
/** `sound_read` is absent from an older server; null and absent both mean "not known". */
export type Evidence = Schemas["EvidenceView"] & { sound_read?: boolean | null };
export type ProofSource = ChecklistItem["unmet"][number][number];
export type Fact = Schemas["FactView"];
export type Point = Schemas["PointView"];
export type ValidationFile = Schemas["FileView"];
export type FileKind = ValidationFile["kind"];
export type PartnerType = NonNullable<ValidationView["track"]>;
/** What is optional here is absent from an older server; null also means "not known". */
export type Manifest = Omit<Schemas["PackageManifestView"], "points" | "files" | "removed_files" | "items"> & {
  points: (Schemas["PackagePointView"] & { source?: "demo" | "partner" | null })[];
  files: (Schemas["PackageFileView"] & { entry?: string | null })[];
  removed_files: (Schemas["PackageFileView"] & { contradicted?: string[] | null })[];
  items: (Schemas["PackageItemView"] & { must_pass?: boolean | null })[];
  format_version?: string | null;
  validation_id?: string | null;
  cycle_id?: string | null;
  origin?: "first" | "resubmit" | "renewal" | null;
};
export type PackageView = Omit<Schemas["PackageView"], "manifest"> & { manifest: Manifest };
export type Stop = ValidationView["stops"][number];
export type ValidationSettings = Schemas["ValidationSettingsView"];

/** What the server says for a part of the app that is still to come. */
export const NOT_READY = "not_available_yet";

export interface ValidationsApi {
  list(): Promise<ValidationSummary[]>;
  get(id: string): Promise<ValidationView>;
  create(body: { partner_name: string; product_name: string }): Promise<ValidationView>;
  getSettings(): Promise<ValidationSettings>;
  putSettings(body: Schemas["ValidationSettingsBody"]): Promise<ValidationSettings>;
  setExpectations(id: string, text: string): Promise<ValidationView>;
  setTrack(id: string, track: PartnerType): Promise<ValidationView>;
  setUserAgent(id: string, product: string): Promise<ValidationView>;
  /** A no needs a reason. */
  setFact(id: string, factId: string, value: boolean, reason?: string): Promise<ValidationView>;
  addPoint(id: string, body: Schemas["PointBody"]): Promise<ValidationView>;
  answerPoint(id: string, pointId: string, body: Schemas["PointAnswerBody"]): Promise<ValidationView>;
  setRepo(id: string, repo: string): Promise<ValidationView>;
  claim(id: string, itemId: string, words: string): Promise<ValidationView>;
  check(id: string): Promise<ValidationView>;
  markAlertSeen(id: string, alertId: number): Promise<ValidationView>;
  /** A new round of checking: files, points and answers stay, every item is checked again. */
  startNewCheck(id: string): Promise<ValidationView>;
  /** The package as it would be sent now; after sending, the one that was sent. */
  getPackage(id: string): Promise<PackageView>;
  /** Approves the package with this hash, and is refused if it is no longer the same. */
  approvePackage(id: string, manifestSha256: string): Promise<PackageView>;
  /**
   * Sends the approved package if it has this hash, and is refused if it is no longer the same.
   * Can take minutes. Sending the same package again changes nothing.
   */
  sendPackage(id: string, manifestSha256: string): Promise<PackageView>;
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

async function answer<T>(asked: Promise<Response>): Promise<T> {
  let resp: Response;
  try {
    resp = await asked;
  } catch (err) {
    if (err instanceof ApiError || (err as Error)?.name === "AbortError") throw err;
    throw new ApiError(0, UNREACHABLE, "network");
  }
  if (!resp.ok) throw await refusal(resp);
  const body: unknown = await resp.json().catch(() => null);
  if (record(body) === null) throw new ApiError(resp.status, UNREACHABLE, "bad_body");
  return body as T;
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
    setTrack: (id, track) => write("PUT", at(id, "/track"), { track }),
    setUserAgent: (id, product) => write("PUT", at(id, "/user-agent"), { product }),
    setFact: (id, factId, value, reason) => write("PUT", at(id, `/facts/${enc(factId)}`), { value, reason: reason ?? null }),
    addPoint: (id, body) => write("POST", at(id, "/points"), body),
    answerPoint: (id, pointId, body) => write("PUT", at(id, `/points/${enc(pointId)}`), body),
    setRepo: (id, repo) => write("PUT", at(id, "/source"), { repo }),
    claim: (id, itemId, words) => write("POST", at(id, `/items/${enc(itemId)}/claim`), { words }),
    check: (id) => write("POST", at(id, "/check")),
    markAlertSeen: (id, alertId) => write("POST", at(id, `/alerts/${alertId}/seen`)),
    startNewCheck: (id) => write("POST", at(id, "/cycles")),
    getPackage: (id) => read(at(id, "/package")),
    approvePackage: (id, manifestSha256) => write("POST", at(id, "/package/approve"), { manifest_sha256: manifestSha256 }),
    sendPackage: (id, manifestSha256) => write("POST", at(id, "/package/send"), { manifest_sha256: manifestSha256 }),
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
