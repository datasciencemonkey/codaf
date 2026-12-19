import { useCallback, useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { formatRenewsUntil } from "../auth/SecureCodeSignIn";
import { MotionSlot, type MotionSlotInputs } from "./MotionSlot";
import type { CodeFlow, SecureCodeClient, SecureCodeFailure, SecureCodeStatus } from "./secureCodeClient";

/**
 * Launch step 1, "Sign in" (design spec §7.2): the secure-code sign-in drawn with pf-* styles.
 *
 * The workstation's SecureCodeSignIn cannot be reused inside `.pf-page` (the button reset strips
 * its skin), so this is the same flow against the same endpoints, through SecureCodeClient. It
 * shows only what the status endpoint returns; no token or device code is ever on the page.
 */

export type SignInView =
  | { kind: "loading" }
  /** The status could not be read at all. */
  | { kind: "unreachable" }
  /** This app has no secure-code sign-in (the backend answered `unavailable`). */
  | { kind: "unavailable" }
  | { kind: "signed_out"; note: string | null }
  | { kind: "starting"; again: boolean }
  | { kind: "code"; flow: CodeFlow; error: string | null; busy: boolean }
  | { kind: "not_enabled"; message: string }
  | { kind: "signed_in"; renewsUntil: number; scopes: string[]; busy: boolean; note: string | null }
  | { kind: "expired"; note: string | null };

/** §7.2: a dead flow (invalid device code, three wrong tries, expired) reads the same to the owner. */
export const RESTART_NOTE = "That sign-in expired. Start again.";

/** The backend codes for a flow that is gone. Other restarts keep their own reason. */
const EXPIRED_FLOW: ReadonlySet<string> = new Set([
  "invalid_device_code",
  "too_many_tries",
  "flow_expired",
  "unknown_flow",
]);

function fromStatus(status: SecureCodeStatus | null, note: string | null = null): SignInView {
  if (status === null) return { kind: "unreachable" };
  switch (status.state) {
    case "signed_in":
      return status.renewsUntil === null
        ? { kind: "signed_out", note }
        : {
            kind: "signed_in",
            renewsUntil: status.renewsUntil,
            scopes: status.scopes,
            busy: false,
            note: null,
          };
    case "sign_in_again":
      return { kind: "expired", note };
    case "signed_out":
      return { kind: "signed_out", note };
    default:
      return { kind: "unavailable" };
  }
}

function wrongCodeNote(error: SecureCodeFailure): string {
  if (error.code === "invalid_confirmation_code" && error.triesLeft !== null) {
    const n = error.triesLeft;
    return `That code didn't match. ${n} ${n === 1 ? "try" : "tries"} left.`;
  }
  return error.message;
}

export interface SignIn {
  view: SignInView;
  start: () => void;
  confirm: (code: string) => void;
  signOut: () => void;
}

/** The sign-in state machine over a SecureCodeClient (signed out → code issued → signed in). */
export function useSignIn(client: SecureCodeClient, onSignedIn?: () => void): SignIn {
  const [view, setView] = useState<SignInView>({ kind: "loading" });
  const viewRef = useRef(view);
  viewRef.current = view;
  const onSignedInRef = useRef(onSignedIn);
  onSignedInRef.current = onSignedIn;
  // A reply that arrives after the page unmounted, or after a newer action, is dropped
  const generation = useRef(0);

  useEffect(() => {
    const gen = ++generation.current;
    void client.status().then((status) => {
      if (gen === generation.current) setView(fromStatus(status));
    });
    return () => {
      generation.current += 1;
    };
  }, [client]);

  const start = useCallback(() => {
    const from = viewRef.current;
    if (from.kind !== "signed_out" && from.kind !== "expired") return;
    const again = from.kind === "expired";
    const gen = ++generation.current;
    setView({ kind: "starting", again });
    void client.start().then((result) => {
      if (gen !== generation.current) return;
      if (result.ok) setView({ kind: "code", flow: result.value, error: null, busy: false });
      else if (result.error.code === "not_enabled") {
        setView({ kind: "not_enabled", message: result.error.message });
      } else {
        setView(again ? { kind: "expired", note: result.error.message } : { kind: "signed_out", note: result.error.message });
      }
    });
  }, [client]);

  const confirm = useCallback(
    (code: string) => {
      const from = viewRef.current;
      if (from.kind !== "code" || from.busy) return;
      if (!code.trim()) {
        // The backend's own copy for an empty code; nothing is sent and no try is used
        setView({ ...from, error: "Enter the confirmation code." });
        return;
      }
      const gen = ++generation.current;
      setView({ ...from, busy: true });
      void client.confirm(from.flow.flowId, code).then((result) => {
        if (gen !== generation.current) return;
        if (result.ok) {
          const next = fromStatus(result.value);
          setView(next);
          if (next.kind === "signed_in") onSignedInRef.current?.();
        } else if (result.error.restart) {
          // A store failure or a declined sign-in is not an expiry: say what the backend said
          const note = EXPIRED_FLOW.has(result.error.code) ? RESTART_NOTE : result.error.message;
          setView({ kind: "signed_out", note });
        } else {
          setView({ ...from, busy: false, error: wrongCodeNote(result.error) });
        }
      });
    },
    [client]
  );

  const signOut = useCallback(() => {
    const from = viewRef.current;
    if (from.kind !== "signed_in" || from.busy) return;
    const gen = ++generation.current;
    setView({ ...from, busy: true, note: null });
    void client.signOut().then((result) => {
      if (gen !== generation.current) return;
      setView(result.ok ? fromStatus(result.value) : { ...from, busy: false, note: result.error.message });
    });
  }, [client]);

  return { view, start, confirm, signOut };
}

/** `data-state` names, one per §7.2 row (and the two this page adds). */
export function stateName(view: SignInView): string {
  switch (view.kind) {
    case "signed_out":
      return "signed-out";
    case "not_enabled":
      return "not-enabled";
    case "signed_in":
      return "signed-in";
    case "code":
      return view.error ? "wrong-code" : "code";
    default:
      return view.kind;
  }
}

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

function CopyButton({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1500);
    return () => window.clearTimeout(timer);
  }, [copied]);
  if (typeof navigator === "undefined" || !navigator.clipboard?.writeText) return null;
  return (
    <button
      type="button"
      className="pf-btn-quiet"
      aria-label={label}
      onClick={() => {
        void navigator.clipboard.writeText(value).then(
          () => setCopied(true),
          () => setCopied(false)
        );
      }}
    >
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

const OBO_LINE = "Workers: running as you (OBO, limited)";

function StatusLine({ text, ok = false }: { text: string; ok?: boolean }) {
  return (
    <p className="pf-status-line">
      <span className={ok ? "pf-dot is-ok" : "pf-dot"} aria-hidden="true" />
      {text}
    </p>
  );
}

function Note({ text }: { text: string | null }) {
  // tabIndex -1: when the only button is disabled (not enabled), focus can land on the reason
  return text ? (
    <p className="pf-note" role="alert" tabIndex={-1}>
      {text}
    </p>
  ) : null;
}

function CodePanel({
  view,
  onConfirm,
  inputRef,
}: {
  view: Extract<SignInView, { kind: "code" }>;
  onConfirm: (code: string) => void;
  inputRef: RefObject<HTMLInputElement | null>;
}) {
  const [code, setCode] = useState("");
  const inputId = useId();
  const { flow } = view;
  // The confirmation input takes focus as the panel appears and keeps it after a wrong code
  useEffect(() => {
    if (!view.busy) inputRef.current?.focus();
  }, [view.busy, view.error, inputRef]);
  return (
    <ol className="pf-code-steps">
      <li>
        <span className="pf-code-row">
          <span className="pf-code-key">1. Open</span>
          {isSafeLink(flow.verificationUri) ? (
            <a className="pf-code-url" href={flow.verificationUri} target="_blank" rel="noopener noreferrer">
              {flow.verificationUri}
            </a>
          ) : (
            <span className="pf-code-url">{flow.verificationUri}</span>
          )}
        </span>
        <CopyButton value={flow.verificationUri} label="Copy the link" />
      </li>
      <li>
        <span className="pf-code-row">
          <span className="pf-code-key">2. Enter this code</span>
          <span className="pf-code-big" data-testid="launch-user-code">
            {flow.userCode}
          </span>
        </span>
        <CopyButton value={flow.userCode} label="Copy the code" />
      </li>
      <li>
        <form
          className="pf-code-confirm"
          onSubmit={(e) => {
            e.preventDefault();
            onConfirm(code);
          }}
        >
          <label className="pf-code-key" htmlFor={inputId}>
            3. Paste the confirmation code Databricks shows you
          </label>
          <input
            ref={inputRef}
            id={inputId}
            className="pf-code-input"
            autoComplete="off"
            spellCheck={false}
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
          <button type="submit" className="pf-btn" disabled={view.busy} aria-busy={view.busy}>
            Finish sign-in
          </button>
        </form>
        <Note text={view.error} />
      </li>
    </ol>
  );
}

/** The `signin-seal` slot's state input (§10): 0 signed out, 1 code issued, 2 signed in, 3 expired. */
const SEAL_STATE: Record<SignInView["kind"], MotionSlotInputs["signin-seal"]["state"]> = {
  loading: 0,
  unreachable: 0,
  unavailable: 0,
  signed_out: 0,
  starting: 0,
  not_enabled: 0,
  code: 1,
  signed_in: 2,
  expired: 3,
};

export interface SignInStepProps {
  signIn: SignIn;
  /** Where Launch puts focus while signed out (§7.4). */
  buttonRef?: RefObject<HTMLButtonElement | null>;
}

export function SignInStep({ signIn, buttonRef }: SignInStepProps) {
  const { view } = signIn;
  const inputRef = useRef<HTMLInputElement | null>(null);
  const titleId = useId();
  const stepRef = useRef<HTMLElement | null>(null);
  const done = view.kind === "signed_in";
  const name = stateName(view);
  // A busy button is disabled under focus and the state name does not change, so key on busy too
  const busy = "busy" in view && view.busy;
  // When a step change takes focus away (the panel unmounts, a busy button is disabled), give it
  // to the step's control, or to the reason when there is no usable control
  useEffect(() => {
    if (name === "loading" || name === "code" || name === "wrong-code") return;
    const active = document.activeElement as HTMLElement | null;
    const lost =
      !active || active === document.body || !active.isConnected || (active as HTMLButtonElement).disabled;
    if (!lost) return;
    stepRef.current?.querySelector<HTMLElement>("button:not(:disabled), .pf-note")?.focus();
  }, [name, busy]);

  let body: ReactNode = null;
  switch (view.kind) {
    case "loading":
      break;
    case "unreachable":
      body = <Note text="Couldn't check your sign-in. Reload the page to try again." />;
      break;
    case "unavailable":
      body = <StatusLine text="Secure-code sign-in isn't available on this app." />;
      break;
    case "signed_out":
    case "starting":
    case "not_enabled": {
      const again = view.kind === "starting" && view.again;
      const busy = view.kind === "starting";
      body = (
        <>
          <StatusLine text={again ? "Your sign-in has expired." : OBO_LINE} />
          <button
            ref={buttonRef}
            type="button"
            className="pf-btn"
            disabled={busy || view.kind === "not_enabled"}
            aria-busy={busy}
            onClick={signIn.start}
          >
            {busy && <span className="pf-spinner" aria-hidden="true" />}
            {again ? "Sign in again" : "Sign in with secure code"}
          </button>
          <Note text={view.kind === "signed_out" ? view.note : view.kind === "not_enabled" ? view.message : null} />
        </>
      );
      break;
    }
    case "expired":
      body = (
        <>
          <StatusLine text="Your sign-in has expired." />
          <button ref={buttonRef} type="button" className="pf-btn" onClick={signIn.start}>
            Sign in again
          </button>
          <Note text={view.note} />
        </>
      );
      break;
    case "code":
      body = <CodePanel view={view} onConfirm={signIn.confirm} inputRef={inputRef} />;
      break;
    case "signed_in": {
      const reach = view.scopes.filter((s) => s !== "offline_access").join(" ");
      const renews = formatRenewsUntil(view.renewsUntil, new Date());
      body = (
        <>
          <StatusLine ok text={`Signed in as you${reach ? ` · ${reach}` : ""} · renews until ${renews}`} />
          <button
            type="button"
            className="pf-btn-quiet pf-sign-out"
            disabled={view.busy}
            aria-busy={view.busy}
            onClick={signIn.signOut}
          >
            Sign out
          </button>
          <Note text={view.note} />
        </>
      );
      break;
    }
  }

  return (
    <section
      ref={stepRef}
      className={done ? "pf-step is-done" : "pf-step"}
      aria-labelledby={titleId}
      data-state={name}
      data-done={String(done)}
    >
      <MotionSlot name="signin-seal" inputs={{ state: SEAL_STATE[view.kind] }}>
        <span className="pf-step-n" aria-hidden="true">
          1
        </span>
      </MotionSlot>
      <h3 className="pf-step-title" id={titleId}>
        Sign in
      </h3>
      <div className="pf-step-body">{body}</div>
    </section>
  );
}
