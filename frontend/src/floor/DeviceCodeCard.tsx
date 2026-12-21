import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { DeviceFlowView } from "../api/views";
import { formatClock } from "./connectionsText";
import "./connections.styles.css";

/**
 * One sign-in (Floorplan spec §2.6, §3.3; S3 #211): its dot and name, what it means for runs, the
 * one action, and, while a device flow is live, the three steps of the device-code moment:
 *
 * 1. **Copy this code**: the code in Code type (28/32 mono), Copy, "Copied" for 2 s (§4.2 #20).
 * 2. **Open … ↗**: a link only to an allowed https host (else the address as plain text). It
 *    copies the code too, so one click leaves the owner ready to paste on arrival.
 * 3. **Waiting for you to approve on GitHub**, or Databricks' confirmation code.
 *
 * A step's node fills when the owner has done it. The expiry and Cancel close the steps. When a
 * flow completes here the dot fills and the new status draws in once (§4.2 #19). Presentational:
 * the state is `useConnectionFlows`'.
 */

export type CardMark = "on" | "off" | "pending" | "expired" | "not_set_up";

export interface CardAction {
  label: string;
  onClick(): void;
  busy?: boolean;
  busyLabel?: string;
  /** The thing this sign-in needs: drawn filled (ink, never Lava: Lava is the Next line's). */
  needed?: boolean;
}

export interface DeviceCodeCardProps {
  provider: "databricks" | "github";
  title: string;
  /** Where the owner approves: "GitHub" or "Databricks". */
  site: string;
  mark: CardMark;
  /** What the sign-in means for runs, one sentence per line. Hidden while a flow is live. */
  lines: ReactNode[];
  flow: DeviceFlowView | null;
  primary: CardAction | null;
  secondary: CardAction | null;
  error: string | null;
  confirming: boolean;
  onConfirm?(code: string): void;
  onCancel(): void;
  allowedHosts: readonly string[];
}

const LOOPBACK = new Set(["127.0.0.1", "localhost"]);

/** The address to show, and an href only for an allowed host over https (or loopback http in dev). */
function verificationLink(uri: string, allowedHosts: readonly string[]): { href: string | null; shown: string } {
  try {
    const url = new URL(uri);
    const shown = `${url.host}${url.pathname}`.replace(/\/$/, "");
    const secure = url.protocol === "https:" || (url.protocol === "http:" && LOOPBACK.has(url.hostname));
    const allowed = allowedHosts.includes(url.host) || allowedHosts.includes(url.hostname);
    return { href: secure && allowed ? url.href : null, shown };
  } catch {
    return { href: null, shown: uri };
  }
}

/** An address that wraps after a "/" or a "." rather than mid-word (long workspace hosts). */
function breakable(address: string): ReactNode[] {
  // No lookbehind: Safari before 16.4 throws a SyntaxError on one, which would blank the page
  const parts = address.match(/[^/.]*[/.]|[^/.]+$/g) ?? [address];
  return parts.flatMap((part, i) => (i === 0 ? [part] : [<wbr key={i} />, part]));
}

function OutArrow() {
  return (
    <svg className="fp-out" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
      <path d="M3 7 7 3M3.5 3H7v3.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
    </svg>
  );
}

function Steps({
  provider,
  site,
  flow,
  confirming,
  onConfirm,
  onCancel,
  allowedHosts,
}: Pick<DeviceCodeCardProps, "provider" | "site" | "confirming" | "onConfirm" | "onCancel" | "allowedHosts"> & {
  flow: DeviceFlowView;
}) {
  const [copied, setCopied] = useState(false);
  const [didCopy, setDidCopy] = useState(false);
  const [didOpen, setDidOpen] = useState(false);
  const [code, setCode] = useState("");
  const copyRef = useRef<HTMLButtonElement>(null);
  const codeRef = useRef<HTMLParagraphElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const link = verificationLink(flow.verification_uri, allowedHosts);

  // The code just arrived: the next key press copies it, unless the owner is busy elsewhere
  useEffect(() => {
    const active = document.activeElement;
    const host = copyRef.current?.closest('[role="dialog"]') ?? copyRef.current?.closest("section");
    if (!active || active === document.body || (host && host.contains(active))) copyRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 2_000);
    return () => window.clearTimeout(timer);
  }, [copied]);

  const copy = () => {
    const selectCode = () => {
      // No clipboard (or it refused): leave the code selected for a keyboard copy
      const el = codeRef.current;
      if (el) window.getSelection()?.selectAllChildren(el);
    };
    if (!navigator.clipboard?.writeText) return selectCode();
    void navigator.clipboard.writeText(flow.user_code).then(() => {
      setCopied(true);
      setDidCopy(true);
    }, selectCode);
  };

  // Step 3 follows the provider: GitHub only waits; Databricks always takes the confirmation code
  const waiting = provider === "github";
  const confirm = provider === "databricks";
  return (
    <>
      <ol className="fp-dcc-steps" aria-label={provider === "github" ? "Connect GitHub" : "Sign in with a code"}>
        <li className="fp-dcc-step" data-done={didCopy}>
          <span className="fp-dcc-node" aria-hidden="true">1</span>
          <div className="fp-dcc-body">
            <p className="fp-dcc-say">Copy this code</p>
            <p className={flow.user_code.length > 9 ? "fp-dcc-code is-long" : "fp-dcc-code"} ref={codeRef} translate="no">
              {flow.user_code}
            </p>
            <button
              type="button"
              className="fp-dcc-btn fp-dcc-copy"
              ref={copyRef}
              aria-label={copied ? "Copied" : `Copy the code ${flow.user_code}`}
              onClick={copy}
            >
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
        </li>
        <li className="fp-dcc-step" data-done={didOpen}>
          <span className="fp-dcc-node" aria-hidden="true">2</span>
          <div className="fp-dcc-body">
            {link.href ? (
              <a
                className="fp-dcc-open"
                href={link.href}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => {
                  // The clipboard holds the code when the owner lands there, whatever came between
                  copy();
                  setDidOpen(true);
                  // Back from Databricks with its confirmation code: paste straight in
                  if (confirm) inputRef.current?.focus();
                }}
              >
                Open {site}
                <OutArrow />
              </a>
            ) : (
              <p className="fp-dcc-say">Open this address on {site}:</p>
            )}
            <p className="fp-dcc-where" translate="no">
              {breakable(link.shown)}
            </p>
          </div>
        </li>
        <li className="fp-dcc-step" data-done="false" data-waiting={waiting || undefined}>
          <span className="fp-dcc-node" aria-hidden="true">3</span>
          <div className="fp-dcc-body">
            {waiting ? (
              <p className="fp-dcc-say">Waiting for you to approve on {site}.</p>
            ) : (
              <form
                className="fp-dcc-confirm"
                onSubmit={(e) => {
                  e.preventDefault();
                  onConfirm?.(code);
                }}
              >
                <label className="fp-dcc-say" htmlFor={inputId}>
                  Enter the confirmation code
                </label>
                <span className="fp-dcc-confirm-row">
                  <input
                    id={inputId}
                    ref={inputRef}
                    className="fp-dcc-input"
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    autoComplete="one-time-code"
                    autoCapitalize="characters"
                    spellCheck={false}
                    maxLength={64}
                  />
                  <button type="submit" className="fp-dcc-btn" disabled={confirming}>
                    {confirming ? "Confirming…" : "Confirm"}
                  </button>
                </span>
              </form>
            )}
          </div>
        </li>
      </ol>
      <p className="fp-dcc-foot">
        <span>
          Code expires at{" "}
          <time className="fp-data" dateTime={flow.expires_at}>
            {formatClock(flow.expires_at)}
          </time>
          .
        </span>
        <button type="button" className="fp-text-btn" onClick={onCancel} disabled={confirming}>
          Cancel
        </button>
      </p>
    </>
  );
}

export function DeviceCodeCard({
  provider,
  title,
  site,
  mark,
  lines,
  flow,
  primary,
  secondary,
  error,
  confirming,
  onConfirm,
  onCancel,
  allowedHosts,
}: DeviceCodeCardProps) {
  const titleId = useId();
  const headRef = useRef<HTMLHeadingElement>(null);
  // A connection made while this card is on screen draws in once; one already made does not
  const [just, setJust] = useState(false);
  const shownMark = useRef(mark);
  useEffect(() => {
    if (shownMark.current !== mark && mark === "on") setJust(true);
    shownMark.current = mark;
  }, [mark]);
  useEffect(() => {
    if (!just) return;
    // animationend never fires under reduced motion; the reveal is over by then anyway
    const timer = window.setTimeout(() => setJust(false), 1_000);
    return () => window.clearTimeout(timer);
  }, [just]);

  // The steps went (done, cancelled, expired) with focus inside them: keep it in this card
  const hadFlow = useRef(flow !== null);
  useEffect(() => {
    if (hadFlow.current && !flow && document.activeElement === document.body) headRef.current?.focus();
    hadFlow.current = flow !== null;
  }, [flow]);

  const action = (a: CardAction, className: string) => (
    <button type="button" className={className} disabled={a.busy} onClick={a.onClick} data-primary={a === primary || undefined}>
      {a.busy ? (a.busyLabel ?? a.label) : a.label}
    </button>
  );

  return (
    <section
      className="fp-dcc"
      data-provider={provider}
      data-mark={mark}
      data-just={just ? "connected" : undefined}
      aria-labelledby={titleId}
    >
      <h3 className="fp-dcc-head" id={titleId} ref={headRef} tabIndex={-1}>
        <span className="fp-dcc-dot" aria-hidden="true" />
        <span className="fp-label fp-dcc-title">{title}</span>
      </h3>
      {flow ? (
        <Steps
          key={flow.flow_id}
          provider={provider}
          site={site}
          flow={flow}
          confirming={confirming}
          onConfirm={onConfirm}
          onCancel={onCancel}
          allowedHosts={allowedHosts}
        />
      ) : (
        <>
          <div className="fp-dcc-status" onAnimationEnd={() => setJust(false)}>
            {lines.map((line, i) => (
              <p key={i} className={i === 0 ? "fp-dcc-line is-lead" : "fp-dcc-line"}>
                {line}
              </p>
            ))}
          </div>
          {(primary || secondary) && (
            <div className="fp-dcc-actions">
              {primary && action(primary, primary.needed ? "fp-dcc-btn is-needed" : "fp-dcc-btn")}
              {secondary && action(secondary, "fp-text-btn")}
            </div>
          )}
        </>
      )}
      {error && (
        <p className="fp-dcc-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
