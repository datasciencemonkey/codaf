/** Browser WebAuthn passkey step-up client (ES256 assertion bound to method, path & body SHA-256). */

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
}

/** Request a single-use challenge and sign an assertion via browser navigator.credentials.get. */
export async function buildWebAuthnHeader({
  method,
  pathWithQuery,
  rawBody,
  csrfToken,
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
  });
  if (!chResp.ok) {
    throw new Error(`WebAuthn challenge failed (${chResp.status})`);
  }
  const { challenge, rp_id } = (await chResp.json()) as { challenge: string; rp_id: string };
  const challengeBytes = fromBase64Url(challenge);

  const cred = (await navigator.credentials.get({
    publicKey: {
      challenge: challengeBytes.buffer as ArrayBuffer,
      rpId: rp_id,
      userVerification: "required",
      timeout: 60_000,
    },
  })) as PublicKeyCredential | null;

  if (!cred) {
    throw new Error("WebAuthn assertion cancelled by user");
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

/** Mint a single-use WS ticket bound to sessionId (used in production mode for /ws/terminal). */
export async function mintTerminalWsTicket(
  sessionId: string,
  csrfToken: string,
  devMode: boolean
): Promise<string | null> {
  if (devMode) return null;
  const path = "/api/auth/webauthn/ws-ticket";
  const rawBody = JSON.stringify({ session_id: sessionId });
  const waHeader = await buildWebAuthnHeader({
    method: "POST",
    pathWithQuery: path,
    rawBody,
    csrfToken,
  });
  const resp = await fetch(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CoDAF-CSRF": csrfToken,
      "X-CoDAF-WebAuthn": waHeader,
    },
    body: rawBody,
  });
  if (!resp.ok) {
    throw new Error(`WS ticket mint failed (${resp.status})`);
  }
  const data = (await resp.json()) as { ws_ticket: string };
  return data.ws_ticket;
}
