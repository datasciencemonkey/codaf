import { useCallback, useEffect, useId, useRef, useState } from "react";
import "./secureCodeSignIn.styles.css";

/**
 * "Sign in with secure code" header control (PartyFact spec §6.2, #138).
 *
 * The backend runs the Databricks two-code device sign-in and keeps the credential. This
 * component only ever sees the user code, the verification URL, an opaque flow id and the
 * session state; it never receives a token.
 */

type MutatingHeaders = (
  method: string,
  pathWithQuery: string,
  rawBody: string,
  actionLabel: string
) => Promise<Record<string, string>>;

type SessionState = "signed_out" | "signed_in" | "sign_in_again";

interface SessionStatus {
  state: SessionState;
  renews_until: number | null;
  scopes?: string[];
}

interface Flow {
  flow_id: string;
  user_code: string;
  verification_uri: string;
  tries_left: number;
}

interface FlowError {
  code: string;
  message: string;
  tries_left: number | null;
  restart: boolean;
}

type Panel =
  | { kind: "closed" }
  | { kind: "starting" }
  | { kind: "code"; flow: Flow; error: FlowError | null; busy: boolean }
  | { kind: "not_enabled"; message: string }
  | { kind: "error"; error: FlowError; retry: "start" | "sign_out" }
  | { kind: "account"; busy: boolean };

const STATUS_PATH = "/api/auth/secure-code";
const START_PATH = "/api/auth/secure-code/start";
const CONFIRM_PATH = "/api/auth/secure-code/confirm";
const SIGN_OUT_PATH = "/api/auth/secure-code/sign-out";
const STATUS_REFRESH_MS = 60_000;
const FALLBACK_ERROR: FlowError = {
  code: "network",
  message: "Couldn't reach PartyFact. Check your connection and try again.",
  tries_left: null,
  restart: false,
};

const FORMAT_ERROR: FlowError = {
  code: "invalid_confirmation_code",
  message: "Confirmation codes use only letters, digits and hyphens. Check it and try again.",
  tries_left: null,
  restart: false,
};

/** Only an https link (or a loopback dev URL) becomes a clickable href. */
function isSafeLink(uri: string): boolean {
  try {
    const u = new URL(uri);
    if (u.protocol === "https:") return true;
    return u.protocol === "http:" && (u.hostname === "127.0.0.1" || u.hostname === "localhost");
  } catch {
    return false;
  }
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

function dayKey(d: Date): string {
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

/** "14:05 today", "14:05 tomorrow" or "14:05 on Dec 21" (owner's local time). */
export function formatRenewsUntil(epochSeconds: number, now: Date): string {
  const at = new Date(epochSeconds * 1000);
  const time = `${pad2(at.getHours())}:${pad2(at.getMinutes())}`;
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  if (dayKey(at) === dayKey(now)) return `${time} today`;
  if (dayKey(at) === dayKey(tomorrow)) return `${time} tomorrow`;
  const month = at.toLocaleString("en-US", { month: "short" });
  return `${time} on ${month} ${at.getDate()}`;
}

const SESSION_STATES: ReadonlySet<string> = new Set(["signed_out", "signed_in", "sign_in_again"]);

/** A secure-code status, or null when the reply is anything else (the control stays hidden). */
function asStatus(body: unknown): SessionStatus | null {
  if (!body || typeof body !== "object") return null;
  const b = body as Record<string, unknown>;
  if (typeof b.state !== "string" || !SESSION_STATES.has(b.state)) return null;
  return {
    state: b.state as SessionState,
    renews_until: typeof b.renews_until === "number" ? b.renews_until : null,
    scopes: Array.isArray(b.scopes) ? b.scopes.map(String) : [],
  };
}

async function readFlowError(resp: Response): Promise<FlowError> {
  if (resp.status === 422) {
    await resp.text().catch(() => "");
    return FORMAT_ERROR;
  }
  try {
    const body = await resp.json();
    const err = body?.error;
    if (err && typeof err.message === "string") {
      return {
        code: String(err.code ?? "error"),
        message: err.message,
        tries_left: typeof err.tries_left === "number" ? err.tries_left : null,
        restart: Boolean(err.restart),
      };
    }
  } catch {
    // fall through to the generic message
  }
  return FALLBACK_ERROR;
}

function CopyButton({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const canCopy = typeof navigator !== "undefined" && Boolean(navigator.clipboard?.writeText);
  if (!canCopy) return null;
  return (
    <button
      type="button"
      className="codaf-sc-copy"
      aria-label={label}
      onClick={() => {
        void navigator.clipboard.writeText(value).then(
          () => {
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1500);
          },
          () => setCopied(false)
        );
      }}
    >
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

export interface SecureCodeSignInProps {
  /** Adds the CSRF header (and any step-up the app enforces) to POSTs. */
  mutatingHeaders: MutatingHeaders;
  fetchImpl?: typeof fetch;
  now?: () => Date;
}

export function SecureCodeSignIn({
  mutatingHeaders,
  fetchImpl,
  now = () => new Date(),
}: SecureCodeSignInProps) {
  const doFetch = fetchImpl ?? ((input: RequestInfo | URL, init?: RequestInit) => fetch(input, init));
  const fetchRef = useRef(doFetch);
  fetchRef.current = doFetch;
  const [status, setStatus] = useState<SessionStatus | null>(null);
  const [panel, setPanel] = useState<Panel>({ kind: "closed" });
  const [code, setCode] = useState("");
  const panelId = useId();
  const inputId = useId();
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  // Bumped on close: a reply to an older request must not reopen or change the panel.
  const generation = useRef(0);

  const refresh = useCallback(async () => {
    try {
      const resp = await fetchRef.current(STATUS_PATH);
      // Always read the body: an unread reply keeps the request open in Chrome.
      const body: unknown = await resp.json().catch(() => null);
      setStatus(resp.ok ? asStatus(body) : null);
    } catch {
      setStatus(null);
    }
  }, []);

  useEffect(() => {
    void refresh();
    // Re-check now and then so the 24 h end shows "Sign in again"; never while the tab is hidden.
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden") void refresh();
    }, STATUS_REFRESH_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") void refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refresh]);

  const close = useCallback(() => {
    generation.current += 1;
    setPanel({ kind: "closed" });
    setCode("");
    triggerRef.current?.focus();
  }, []);

  useEffect(() => {
    if (panel.kind === "closed") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [panel.kind, close]);

  const post = useCallback(
    async (path: string, body: unknown, label: string): Promise<Response> => {
      const raw = body === undefined ? "" : JSON.stringify(body);
      const headers = await mutatingHeaders("POST", path, raw, label);
      return fetchRef.current(path, {
        method: "POST",
        headers,
        ...(raw ? { body: raw } : {}),
      });
    },
    [mutatingHeaders]
  );

  const start = useCallback(async () => {
    const gen = (generation.current += 1);
    const current = () => gen === generation.current;
    setCode("");
    setPanel({ kind: "starting" });
    try {
      const resp = await post(START_PATH, undefined, "Sign in with secure code");
      if (!resp.ok) {
        const err = await readFlowError(resp);
        if (!current()) return;
        setPanel(
          err.code === "not_enabled"
            ? { kind: "not_enabled", message: err.message }
            : { kind: "error", error: err, retry: "start" }
        );
        return;
      }
      const flow = (await resp.json()) as Flow;
      if (!current()) return;
      setPanel({ kind: "code", flow, error: null, busy: false });
    } catch {
      if (current()) setPanel({ kind: "error", error: FALLBACK_ERROR, retry: "start" });
    }
  }, [post]);

  const showingFlowId = panel.kind === "code" ? panel.flow.flow_id : null;
  useEffect(() => {
    if (showingFlowId) inputRef.current?.focus();
  }, [showingFlowId]);

  const confirm = useCallback(
    async (flow: Flow) => {
      const value = code.trim();
      if (!value) return;
      const gen = generation.current;
      const current = () => gen === generation.current;
      setPanel({ kind: "code", flow, error: null, busy: true });
      try {
        const resp = await post(
          CONFIRM_PATH,
          { flow_id: flow.flow_id, confirmation_code: value },
          "Finish secure-code sign-in"
        );
        if (!resp.ok) {
          const err = await readFlowError(resp);
          if (!current()) return;
          if (err.restart) {
            setPanel({ kind: "error", error: err, retry: "start" });
          } else {
            setPanel({
              kind: "code",
              flow: { ...flow, tries_left: err.tries_left ?? flow.tries_left },
              error: err,
              busy: false,
            });
          }
          return;
        }
        setStatus(asStatus(await resp.json()));
        setCode("");
        if (current()) setPanel({ kind: "closed" });
      } catch {
        if (current()) setPanel({ kind: "code", flow, error: FALLBACK_ERROR, busy: false });
      }
    },
    [code, post]
  );

  const signOut = useCallback(async () => {
    const gen = generation.current;
    const current = () => gen === generation.current;
    setPanel({ kind: "account", busy: true });
    try {
      const resp = await post(SIGN_OUT_PATH, undefined, "Sign out of secure code");
      if (resp.ok) {
        setStatus(asStatus(await resp.json()));
        if (current()) setPanel({ kind: "closed" });
        return;
      }
      const err = await readFlowError(resp);
      if (current()) setPanel({ kind: "error", error: err, retry: "sign_out" });
    } catch {
      if (current()) setPanel({ kind: "error", error: FALLBACK_ERROR, retry: "sign_out" });
    }
  }, [post]);

  if (status === null) return null;

  const open = panel.kind !== "closed";
  const signedIn = status.state === "signed_in" && status.renews_until !== null;
  const renews = signedIn ? formatRenewsUntil(status.renews_until as number, now()) : "";

  let trigger;
  if (signedIn) {
    trigger = (
      <button
        type="button"
        ref={triggerRef}
        className="codaf-pill is-ok codaf-sc-trigger"
        data-testid="secure-code-signed-in"
        aria-label={`Signed in, renews until ${renews}`}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        title="Background work runs as you with the secure-code sign-in"
        onClick={() => (open ? close() : setPanel({ kind: "account", busy: false }))}
      >
        <span className="codaf-dot" aria-hidden="true" />
        <span className="codaf-sc-trigger-text codaf-sc-long">
          Signed in · renews until {renews}
        </span>
        <span className="codaf-sc-short" aria-hidden="true">
          Signed in
        </span>
      </button>
    );
  } else {
    const again = status.state === "sign_in_again";
    trigger = (
      <button
        type="button"
        ref={triggerRef}
        className={again ? "codaf-sc-trigger is-again" : "codaf-sc-trigger"}
        data-testid="secure-code-sign-in"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        title={
          again
            ? "Your secure-code sign-in ended after 24 hours"
            : "Workers run as you (OBO, limited) until you sign in"
        }
        aria-label={again ? "Sign in again" : "Sign in with secure code"}
        onClick={() => (open ? close() : void start())}
      >
        <span className="codaf-sc-long">{again ? "Sign in again" : "Sign in with secure code"}</span>
        <span className="codaf-sc-short" aria-hidden="true">
          {again ? "Sign in again" : "Sign in"}
        </span>
      </button>
    );
  }

  return (
    <div className="codaf-sc" data-testid="secure-code-signin">
      {trigger}
      {open && (
        <div
          className="codaf-sc-panel"
          id={panelId}
          role="dialog"
          aria-label={panel.kind === "account" ? "Secure-code sign-in" : "Sign in with secure code"}
        >
          <div className="codaf-sc-head">
            <strong>{panel.kind === "account" ? "Secure-code sign-in" : "Sign in with secure code"}</strong>
            <button
              type="button"
              className="btn-ghost codaf-sc-close"
              aria-label="Close"
              onClick={close}
            >
              ×
            </button>
          </div>

          {panel.kind === "starting" && (
            <p className="codaf-sc-muted" role="status">
              Asking Databricks for a sign-in code…
            </p>
          )}

          {panel.kind === "code" && (
            <form
              className="codaf-sc-steps"
              onSubmit={(e) => {
                e.preventDefault();
                void confirm(panel.flow);
              }}
            >
              <ol>
                <li>
                  <span className="codaf-sc-step-label">Open</span>
                  <span className="codaf-sc-row">
                    {isSafeLink(panel.flow.verification_uri) ? (
                      <a
                        href={panel.flow.verification_uri}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="codaf-sc-link"
                      >
                        {panel.flow.verification_uri}
                      </a>
                    ) : (
                      <span className="codaf-sc-link">{panel.flow.verification_uri}</span>
                    )}
                    <CopyButton value={panel.flow.verification_uri} label="Copy link" />
                  </span>
                </li>
                <li>
                  <span className="codaf-sc-step-label">Enter this code</span>
                  <span className="codaf-sc-row">
                    <code className="codaf-sc-code" data-testid="secure-code-user-code">
                      {panel.flow.user_code}
                    </code>
                    <CopyButton value={panel.flow.user_code} label="Copy code" />
                  </span>
                </li>
                <li>
                  <label className="codaf-sc-step-label" htmlFor={inputId}>
                    Paste the confirmation code Databricks shows you
                  </label>
                  <span className="codaf-sc-row">
                    <input
                      ref={inputRef}
                      id={inputId}
                      aria-label="Confirmation code"
                      className="codaf-sc-input"
                      autoComplete="off"
                      spellCheck={false}
                      maxLength={64}
                      value={code}
                      onChange={(e) => setCode(e.target.value)}
                      disabled={panel.busy}
                    />
                    <button
                      type="submit"
                      className="btn-primary"
                      disabled={panel.busy || code.trim() === ""}
                    >
                      Finish sign-in
                    </button>
                  </span>
                </li>
              </ol>
              {panel.error && (
                <p className="codaf-sc-error" role="alert">
                  {panel.error.message}
                  {panel.error.tries_left !== null && panel.error.tries_left > 0 && (
                    <>
                      {" "}
                      {panel.error.tries_left} {panel.error.tries_left === 1 ? "try" : "tries"} left.
                    </>
                  )}
                </p>
              )}
            </form>
          )}

          {panel.kind === "not_enabled" && (
            <p className="codaf-sc-note" data-testid="secure-code-not-enabled" role="alert">
              {panel.message}
            </p>
          )}

          {panel.kind === "error" && (
            <>
              <p className="codaf-sc-error" role="alert">
                {panel.error.message}
              </p>
              <div className="codaf-sc-actions">
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => void (panel.retry === "sign_out" ? signOut() : start())}
                >
                  {panel.error.restart ? "Start again" : "Try again"}
                </button>
              </div>
            </>
          )}

          {panel.kind === "account" && (
            <>
              <p className="codaf-sc-line">
                <span className="codaf-dot codaf-sc-ok-dot" aria-hidden="true" />
                <span>
                  Signed in as you
                  {status.scopes && status.scopes.length > 0 && (
                    <> · {status.scopes.filter((s) => s !== "offline_access").join(", ")}</>
                  )}
                  {renews && <> · renews until {renews}</>}
                </span>
              </p>
              <p className="codaf-sc-muted">
                Background work runs with this sign-in. It lasts 24 hours; then you sign in
                again.
              </p>
              <div className="codaf-sc-actions">
                <button
                  type="button"
                  className="btn-danger-ghost"
                  disabled={panel.busy}
                  onClick={() => void signOut()}
                >
                  Sign out
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
