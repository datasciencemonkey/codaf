import { enc, mutatingHeaders, record, type Http } from "./http";

/**
 * The main agent's skills (#187, PartyFact spec §10): the owner's UC schema, the built-in pack's
 * switch (#280), sharing the bundled skills to UC and add-skill approvals. The contract folds them into `AgentView` (Floorplan §7.2).
 *
 * `SkillsApi` is the narrow transport the Skills screen is given (tests pass a stub of it);
 * `skillsClient` names every route on top of it, so no screen spells a URL.
 */
export interface SkillsApi {
  get(path: string): Promise<Response>;
  send(method: string, path: string, body?: unknown): Promise<Response>;
}

export interface SkillAddition {
  addition_id: string;
  source_kind: "upload" | "git" | "uc";
  source_ref: string;
  skill_name: string;
  description: string;
  bundle_sha256: string;
  files: Array<{ path: string; size: number }>;
  status: "pending" | "publishing" | "published" | "rejected" | "failed" | "removed" | "superseded";
  failure_reason: string | null;
  published_name: string | null;
  created_at: string | null;
}

export interface PublishedSkill {
  full_name: string;
  bundle_name: string | null;
  description: string | null;
  finalized: boolean;
}

/** `GET /api/skills`. */
export interface SkillsPage {
  signed_in: boolean;
  read_only_reason: string | null;
  settings: { catalog: string; schema: string } | null;
  default_catalog: string | null;
  vendored: {
    status: "published" | "failed" | null;
    detail: string | null;
    running: boolean;
    progress: { done: number; total: number } | null;
  };
  published: PublishedSkill[] | null;
  published_error: string | null;
  additions: SkillAddition[];
  limits: { max_upload_bytes: number; max_files: number };
}

/** `GET /api/skills/additions/{id}`: the files of a pending skill, as plain text. */
export interface SkillAdditionDetail {
  skill_md: string;
  text_files: Array<{ path: string; text: string }>;
}

export type SkillInput =
  | { source: "upload"; filename: string; content_base64: string }
  | { source: "git"; url: string }
  | { source: "uc"; name: string };

export type SkillDecision = "approve" | "reject" | "remove";

/**
 * What a decision names: the addition, and for approve the sha256 of the bundle the owner
 * reviewed (`SkillAdditionView.bundle_sha256` on the Floor). Approve is never sent without it.
 */
export type SkillAdditionRef = Pick<SkillAddition, "addition_id"> & { bundle_sha256?: string };

/** A write's outcome; `message` is the backend's plain-words error, or null when it sent none. */
export type SkillsOutcome = { ok: true } | { ok: false; message: string | null };

export interface SkillsClient {
  page(): Promise<{ ok: true; page: SkillsPage } | { ok: false; reachable: boolean }>;
  addition(additionId: string): Promise<SkillAdditionDetail | null>;
  decide(addition: SkillAdditionRef, action: SkillDecision): Promise<SkillsOutcome>;
  saveCatalog(catalog: string): Promise<SkillsOutcome>;
  /**
   * `POST /api/skills/publish-vendored`: copy the built-in skills into the owner's UC schema for
   * other Skills MCP clients (#264). Optional: it turns nothing on or off.
   */
  shareBundled(): Promise<SkillsOutcome>;
  /** `PUT /api/agent/builtin-skills` (#280): the whole built-in pack on or off, for chat and new runs. */
  setBuiltinSkills(enabled: boolean): Promise<SkillsOutcome>;
  add(input: SkillInput): Promise<SkillsOutcome>;
}

/** The Skills transport for the live session: reads time out at 30 s, writes carry the CSRF. */
export function createSkillsApi(http: Http, csrf: () => string): SkillsApi {
  return {
    get: (path) => http.get(path, 30_000),
    send: (method, path, body) => {
      const raw = body === undefined ? "" : JSON.stringify(body);
      return http.transport.fetch(path, {
        method,
        headers: mutatingHeaders(csrf()),
        body: raw || undefined,
      });
    },
  };
}

async function errorMessage(resp: Response): Promise<string | null> {
  try {
    const body = await resp.json();
    const msg = body?.error?.message ?? body?.detail;
    return typeof msg === "string" && msg ? msg : null;
  } catch {
    return null;
  }
}

async function outcome(resp: Promise<Response>): Promise<SkillsOutcome> {
  const r = await resp;
  if (!r.ok) return { ok: false, message: await errorMessage(r) };
  // Always read the body: an unread reply keeps the request open in Chrome
  await r.json().catch(() => null);
  return { ok: true };
}

const additionPath = (additionId: string) => `/api/skills/additions/${enc(additionId)}`;

function asDetail(body: unknown): SkillAdditionDetail | null {
  const b = record(body);
  if (!b || typeof b.skill_md !== "string") return null;
  const files = Array.isArray(b.text_files) ? b.text_files : [];
  return {
    skill_md: b.skill_md,
    text_files: files.filter(
      (f: unknown): f is { path: string; text: string } =>
        typeof f === "object" &&
        f !== null &&
        typeof (f as { path?: unknown }).path === "string" &&
        typeof (f as { text?: unknown }).text === "string"
    ),
  };
}

export function skillsClient(api: SkillsApi): SkillsClient {
  return {
    async page() {
      try {
        const resp = await api.get("/api/skills");
        const body = await resp.json().catch(() => null);
        if (!resp.ok || !body || typeof body.signed_in !== "boolean") return { ok: false, reachable: true };
        return { ok: true, page: body as SkillsPage };
      } catch {
        return { ok: false, reachable: false };
      }
    },
    async addition(additionId) {
      const resp = await api.get(additionPath(additionId));
      const body = await resp.json().catch(() => null);
      return resp.ok ? asDetail(body) : null;
    },
    async decide(addition, action) {
      if (action === "approve" && !addition.bundle_sha256) return { ok: false, message: null };
      return outcome(
        api.send(
          "POST",
          `${additionPath(addition.addition_id)}/${action}`,
          action === "approve" ? { expected_sha256: addition.bundle_sha256 } : undefined
        )
      );
    },
    saveCatalog: (catalog) => outcome(api.send("PUT", "/api/skills/settings", { catalog })),
    shareBundled: () => outcome(api.send("POST", "/api/skills/publish-vendored")),
    setBuiltinSkills: (enabled) => outcome(api.send("PUT", "/api/agent/builtin-skills", { enabled })),
    add: (input) => outcome(api.send("POST", "/api/skills/additions", input)),
  };
}
