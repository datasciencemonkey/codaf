/**
 * Typed client for the secure-code sign-in endpoints (#138, project-knowhow/v1-secure-code-138.md):
 * `GET /api/auth/secure-code`, `POST …/start`, `POST …/confirm`, `POST …/sign-out`, behind the
 * owner check, Origin and the `X-CoDAF-CSRF` header (token from `/api/me`).
 *
 * The backend keeps the device code and every token. Each reply is parsed field by field, so the
 * page only ever holds the user code, the verification URL, an opaque flow id and the session
 * state, whatever else a reply carries.
 */

export type SessionState = "signed_out" | "signed_in" | "sign_in_again" | "unavailable";

export interface SecureCodeStatus {
  state: SessionState;
  /** Epoch seconds the signed-in session renews until; null unless signed in. */
  renewsUntil: number | null;
  scopes: string[];
}

export interface CodeFlow {
  flowId: string;
  userCode: string;
  verificationUri: string;
  triesLeft: number;
}

/** A failed step. `message` is the backend's fixed copy, never IdP text. */
export interface SecureCodeFailure {
  code: string;
  message: string;
  triesLeft: number | null;
  /** The pending flow is gone: the owner must start again. */
  restart: boolean;
}

export type Result<T> = { ok: true; value: T } | { ok: false; error: SecureCodeFailure };

export interface SecureCodeClient {
  /** The session, or null when the status could not be read at all. */
  status(): Promise<SecureCodeStatus | null>;
  start(): Promise<Result<CodeFlow>>;
  confirm(flowId: string, confirmationCode: string): Promise<Result<SecureCodeStatus>>;
  signOut(): Promise<Result<SecureCodeStatus>>;
  /** The owner's user name from `/api/me`, or null. */
  identity(): Promise<string | null>;
}

const BASE = "/api/auth/secure-code";

/** Adds the passkey step-up header the backend demands of mutating routes when it is active. */
export type StepUp = (params: { method: string; pathWithQuery: string; rawBody: string; csrfToken: string }) => Promise<string>;

export const NETWORK_FAILURE: SecureCodeFailure = {
  code: "network",
  message: "Couldn't reach PartyFact. Check your connection and try again.",
  triesLeft: null,
  restart: false,
};

const FORMAT_FAILURE: SecureCodeFailure = {
  code: "invalid_confirmation_code",
  message: "Confirmation codes use only letters, digits and hyphens. Check it and try again.",
  triesLeft: null,
  restart: false,
};

const STATES: ReadonlySet<string> = new Set(["signed_out", "signed_in", "sign_in_again", "unavailable"]);

const UNAVAILABLE: SecureCodeStatus = { state: "unavailable", renewsUntil: null, scopes: [] };

function asStatus(body: unknown): SecureCodeStatus {
  if (!body || typeof body !== "object") return UNAVAILABLE;
  const b = body as Record<string, unknown>;
  if (typeof b.state !== "string" || !STATES.has(b.state)) return UNAVAILABLE;
  return {
    state: b.state as SessionState,
    renewsUntil: typeof b.renews_until === "number" ? b.renews_until : null,
    scopes: Array.isArray(b.scopes) ? b.scopes.filter((s): s is string => typeof s === "string") : [],
  };
}

function asFlow(body: unknown): CodeFlow | null {
  if (!body || typeof body !== "object") return null;
  const b = body as Record<string, unknown>;
  if (
    typeof b.flow_id !== "string" ||
    typeof b.user_code !== "string" ||
    typeof b.verification_uri !== "string"
  ) {
    return null;
  }
  return {
    flowId: b.flow_id,
    userCode: b.user_code,
    verificationUri: b.verification_uri,
    triesLeft: typeof b.tries_left === "number" ? b.tries_left : 3,
  };
}

const NOT_AUTHORISED: SecureCodeFailure = {
  code: "forbidden",
  message: "PartyFact didn't accept this request from the page. Reload it and try again.",
  triesLeft: null,
  restart: false,
};

const SERVER_FAILURE: SecureCodeFailure = {
  code: "server",
  message: "PartyFact had a problem. Try again.",
  triesLeft: null,
  restart: false,
};

export const STEP_UP_FAILURE: SecureCodeFailure = {
  code: "step_up",
  message: "Confirm with your passkey to continue.",
  triesLeft: null,
  restart: false,
};

function asFailure(status: number, body: unknown): SecureCodeFailure {
  if (status === 422) return FORMAT_FAILURE;
  const err = (body as { error?: Record<string, unknown> } | null)?.error;
  if (err && typeof err.message === "string") {
    return {
      code: typeof err.code === "string" ? err.code : "error",
      message: err.message,
      triesLeft: typeof err.tries_left === "number" ? err.tries_left : null,
      restart: Boolean(err.restart),
    };
  }
  // Not the secure-code error shape: the owner/Origin/CSRF/passkey middleware or the proxy
  if (status === 401 || status === 403) return NOT_AUTHORISED;
  return SERVER_FAILURE;
}

interface Me {
  owner: string | null;
  csrf: string;
  /** The backend wants a passkey assertion on mutating routes (an owner who enrolled one). */
  stepUp: boolean;
}

async function readMe(fetchImpl: typeof fetch): Promise<Me> {
  const resp = await fetchImpl("/api/me");
  // Always read the body: an unread reply keeps the request open in Chrome
  const body = (await resp.json().catch(() => null)) as Record<string, unknown> | null;
  if (!resp.ok || !body) throw new Error("me");
  return {
    owner: typeof body.owner_user === "string" ? body.owner_user : null,
    csrf: typeof body.csrf_token === "string" ? body.csrf_token : "",
    stepUp: !body.dev_mode && Boolean(body.webauthn_active),
  };
}

/**
 * @param stepUp builds the `X-CoDAF-WebAuthn` header, as the workstation's mutatingHeaders does.
 *   Passkeys are off in v1, but an owner who enrolled one is still asked for it on every POST.
 */
export function createSecureCodeClient(
  fetchImpl: typeof fetch = (i, o) => fetch(i, o),
  stepUp?: StepUp
): SecureCodeClient {
  let me: Promise<Me> | null = null;

  const loadMe = (): Promise<Me> => {
    if (!me) {
      const pending = readMe(fetchImpl);
      me = pending;
      // A failed read is not cached: the next call asks again
      pending.catch(() => {
        if (me === pending) me = null;
      });
    }
    return me;
  };

  async function post<T>(path: string, payload: unknown, parse: (b: unknown) => T | null): Promise<Result<T>> {
    let headers: Record<string, string>;
    const rawBody = JSON.stringify(payload);
    try {
      const { csrf, stepUp: needsStepUp } = await loadMe();
      headers = { "Content-Type": "application/json", ...(csrf ? { "X-CoDAF-CSRF": csrf } : {}) };
      if (needsStepUp && stepUp) {
        try {
          headers["X-CoDAF-WebAuthn"] = await stepUp({ method: "POST", pathWithQuery: path, rawBody, csrfToken: csrf });
        } catch {
          return { ok: false, error: STEP_UP_FAILURE };
        }
      }
    } catch {
      return { ok: false, error: NETWORK_FAILURE };
    }
    try {
      const resp = await fetchImpl(path, { method: "POST", headers, body: rawBody });
      const body: unknown = await resp.json().catch(() => null);
      if (!resp.ok) return { ok: false, error: asFailure(resp.status, body) };
      const value = parse(body);
      return value === null ? { ok: false, error: NETWORK_FAILURE } : { ok: true, value };
    } catch {
      return { ok: false, error: NETWORK_FAILURE };
    }
  }

  return {
    async status() {
      try {
        const resp = await fetchImpl(BASE);
        const body: unknown = await resp.json().catch(() => null);
        return resp.ok ? asStatus(body) : null;
      } catch {
        return null;
      }
    },
    start: () => post(`${BASE}/start`, {}, asFlow),
    confirm: (flowId, confirmationCode) =>
      post(
        `${BASE}/confirm`,
        { flow_id: flowId, confirmation_code: confirmationCode.trim() },
        asStatus
      ),
    signOut: () => post(`${BASE}/sign-out`, {}, asStatus),
    async identity() {
      return loadMe().then(
        (m) => m.owner,
        () => null
      );
    },
  };
}
