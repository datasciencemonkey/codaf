/** Browser WebAuthn passkey enrollment & step-up client (ES256 assertion + WS tickets). */

export class WebAuthnCancelledError extends Error {
  constructor(message = "Passkey prompt was cancelled") {
    super(message);
    this.name = "WebAuthnCancelledError";
  }
}

function toBase64Url(buf: ArrayBuffer | Uint8Array): string {
  const bytes = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  let binary = "";
  for (let i = 0; i < bytes.byteLength; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function fromBase64Url(b64u: string): Uint8Array {
  const pad = "=".repeat((4 - (b64u.length % 4)) % 4);
  const b64 = (b64u + pad).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(b64);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) {
    out[i] = raw.charCodeAt(i);
  }
  return out;
}

/** Convert a SubjectPublicKeyInfo DER ArrayBuffer to PEM format. */
export function spkiToPem(spki: ArrayBuffer): string {
  const bytes = new Uint8Array(spki);
  let binary = "";
  for (let i = 0; i < bytes.byteLength; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  const b64 = btoa(binary);
  const lines = b64.match(/.{1,64}/g) ?? [b64];
  return `-----BEGIN PUBLIC KEY-----\n${lines.join("\n")}\n-----END PUBLIC KEY-----\n`;
}

export async function sha256Hex(rawBody: string): Promise<string> {
  const data = new TextEncoder().encode(rawBody);
  const digest = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export interface StepUpParams {
  method: string;
  pathWithQuery: string;
  rawBody: string;
  csrfToken: string;
  signal?: AbortSignal;
}

export interface RegisterPasskeyParams {
  ownerUser: string;
  rpId: string;
  csrfToken: string;
  setupCode?: string;
}

/** Enroll a new ES256 passkey via navigator.credentials.create() and register its attestation. */
export async function registerPasskey({
  ownerUser,
  rpId,
  csrfToken,
  setupCode,
}: RegisterPasskeyParams): Promise<{ credential_id: string; registered: boolean }> {
  if (typeof navigator === "undefined" || !navigator.credentials?.create) {
    throw new Error("Passkey creation is not supported in this browser");
  }
  const optResp = await fetch("/api/auth/webauthn/register/options", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CoDAF-CSRF": csrfToken,
    },
    body: "{}",
  });
  if (!optResp.ok) {
    throw new Error(`Passkey registration options failed (${optResp.status})`);
  }
  const opts = (await optResp.json()) as { challenge: string; rp_id?: string };
  const challengeBytes = fromBase64Url(opts.challenge);
  const effectiveRpId = opts.rp_id || rpId;
  const userIdBytes = new TextEncoder().encode(ownerUser).slice(0, 64);

  let created: PublicKeyCredential | null;
  try {
    created = (await navigator.credentials.create({
      publicKey: {
        challenge: challengeBytes.buffer as ArrayBuffer,
        rp: { id: effectiveRpId, name: "CoDAF Control Plane" },
        user: {
          id: userIdBytes.buffer as ArrayBuffer,
          name: ownerUser,
          displayName: ownerUser,
        },
        pubKeyCredParams: [{ type: "public-key", alg: -7 }], // ES256 (P-256)
        authenticatorSelection: {
          userVerification: "required",
          residentKey: "preferred",
        },
        attestation: "none",
        timeout: 60_000,
      },
    })) as PublicKeyCredential | null;
  } catch (err) {
    if (err instanceof DOMException && err.name === "NotAllowedError") {
      throw new WebAuthnCancelledError("Passkey enrollment was cancelled or timed out");
    }
    throw err;
  }

  if (!created) {
    throw new WebAuthnCancelledError("Passkey enrollment was cancelled");
  }

  const attResp = created.response as AuthenticatorAttestationResponse;
  if (!attResp.clientDataJSON || !attResp.attestationObject) {
    throw new Error("Browser authenticator did not return attestationObject/clientDataJSON");
  }

  const resp = await fetch("/api/auth/webauthn/register", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CoDAF-CSRF": csrfToken,
    },
    body: JSON.stringify({
      client_data_json: toBase64Url(attResp.clientDataJSON),
      attestation_object: toBase64Url(attResp.attestationObject),
      setup_code: setupCode?.trim() || null,
    }),
  });
  if (!resp.ok) {
    let detail = `Passkey registration failed (${resp.status})`;
    try {
      const data = await resp.json();
      if (typeof data?.detail === "string") detail = data.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await resp.json()) as { credential_id: string; registered: boolean };
}

/** Request a single-use challenge and sign an assertion via browser navigator.credentials.get. */
export async function buildWebAuthnHeader({
  method,
  pathWithQuery,
  rawBody,
  csrfToken,
  signal,
}: StepUpParams): Promise<string> {
  if (typeof navigator === "undefined" || !navigator.credentials?.get) {
    throw new Error("WebAuthn is not supported in this browser");
  }
  const bodySha256 = await sha256Hex(rawBody);
  const chResp = await fetch("/api/auth/webauthn/challenge", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CoDAF-CSRF": csrfToken,
    },
    body: JSON.stringify({
      method: method.toUpperCase(),
      path_with_query: pathWithQuery,
      body_sha256: bodySha256,
    }),
    signal,
  });
  if (!chResp.ok) {
    throw new Error(`WebAuthn challenge failed (${chResp.status})`);
  }
  const { challenge, rp_id } = (await chResp.json()) as { challenge: string; rp_id: string };
  const challengeBytes = fromBase64Url(challenge);

  let cred: PublicKeyCredential | null;
  try {
    cred = (await navigator.credentials.get({
      signal,
      publicKey: {
        challenge: challengeBytes.buffer as ArrayBuffer,
        rpId: rp_id,
        userVerification: "required",
        timeout: 60_000,
      },
    })) as PublicKeyCredential | null;
  } catch (err) {
    if (
      err instanceof DOMException &&
      (err.name === "NotAllowedError" || err.name === "AbortError")
    ) {
      throw new WebAuthnCancelledError("Passkey verification was cancelled");
    }
    throw err;
  }

  if (!cred) {
    throw new WebAuthnCancelledError("WebAuthn assertion cancelled by user");
  }
  const resp = cred.response as AuthenticatorAssertionResponse;
  const payload = {
    credential_id: cred.id,
    client_data_json: toBase64Url(resp.clientDataJSON),
    authenticator_data: toBase64Url(resp.authenticatorData),
    signature: toBase64Url(resp.signature),
  };
  return toBase64Url(new TextEncoder().encode(JSON.stringify(payload)));
}

/** Mint a single-use WS ticket bound to sessionId (used when WebAuthn step-up is active). */
export async function mintTerminalWsTicket(
  sessionId: string,
  csrfToken: string,
  devMode: boolean,
  signal?: AbortSignal
): Promise<string | null> {
  if (devMode) return null;
  const path = "/api/auth/webauthn/ws-ticket";
  const rawBody = JSON.stringify({ session_id: sessionId });
  const waHeader = await buildWebAuthnHeader({
    method: "POST",
    pathWithQuery: path,
    rawBody,
    csrfToken,
    signal,
  });
  const resp = await fetch(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CoDAF-CSRF": csrfToken,
      "X-CoDAF-WebAuthn": waHeader,
    },
    body: rawBody,
    signal,
  });
  if (!resp.ok) {
    throw new Error(`WS ticket mint failed (${resp.status})`);
  }
  const data = (await resp.json()) as { ws_ticket: string };
  return data.ws_ticket;
}
