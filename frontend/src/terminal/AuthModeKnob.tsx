import { useEffect, useState } from "react";

/**
 * One alternative terminal bearer mode a server-side auth plugin contributed (#122).
 * Every label and badge comes from the server; this component never names a plugin.
 */
export interface AuthModeOption {
  id: string;
  label: string;
  state?: string;
  badge?: string | null;
  detail?: string | null;
  error?: string | null;
  scopes?: string[];
  can_forget?: boolean;
  flow_id?: string | null;
  user_code?: string | null;
  verification_uri?: string | null;
  code_expires_at?: number | null;
  token_expires_at?: number | null;
  last_refresh_at?: number | null;
  next_refresh_at?: number | null;
  session_expires_at?: number | null;
}

export interface AuthModeKnobStatus {
  selected: string;
  options: AuthModeOption[];
}

export type AuthModeAction = (modeId: string, label: string) => Promise<void> | void;

interface Props {
  knob: AuthModeKnobStatus;
  busy?: boolean;
  clientError?: string | null;
  touchIdSuffix?: string;
  nowSeconds?: number;
  onSelect?: AuthModeAction;
  onForget?: AuthModeAction;
}

function firstLine(raw: string | null | undefined): string {
  const line =
    (raw ?? "")
      .split(/\r?\n/)
      .map((l) => l.trim())
      .find((l) => l.length > 0) ?? "";
  return line.length > 160 ? `${line.slice(0, 157)}…` : line;
}

function span(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return `${s} s`;
  if (s < 90 * 60) return `${Math.round(s / 60)} min`;
  return `${Math.round(s / 3600)} h`;
}

/** Only http(s) sign-in links become clickable; anything else is shown as plain text. */
function safeLink(raw: string | null | undefined): URL | null {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    if (url.username || url.password) return null; // userinfo tricks: https://real@evil/
    return url.protocol === "https:" || url.protocol === "http:" ? url : null;
  } catch {
    return null;
  }
}

function useNow(fixed: number | undefined, ticking: boolean): number {
  const [now, setNow] = useState(() => fixed ?? Math.floor(Date.now() / 1000));
  useEffect(() => {
    if (fixed !== undefined) {
      setNow(fixed);
      return;
    }
    setNow(Math.floor(Date.now() / 1000));
    if (!ticking) return;
    const t = window.setInterval(() => setNow(Math.floor(Date.now() / 1000)), 15000);
    return () => window.clearInterval(t);
  }, [fixed, ticking]);
  return now;
}

export function AuthModeKnob({
  knob,
  busy = false,
  clientError = null,
  touchIdSuffix = "",
  nowSeconds,
  onSelect,
  onForget,
}: Props) {
  const alt = knob.options.find((o) => o.id !== "obo") ?? null;
  const state = alt?.state ?? "off";
  const now = useNow(nowSeconds, state === "active" || state === "enabling");
  if (!alt) return null;

  const onAlt = knob.selected === alt.id || state === "enabling";
  const errorLine = firstLine(clientError) || firstLine(alt.error);
  const link = safeLink(alt.verification_uri);
  const freshness: string[] = [];
  if (state === "active") {
    if (alt.token_expires_at) freshness.push(`token fresh for ${span(alt.token_expires_at - now)}`);
    if (alt.last_refresh_at) freshness.push(`refreshed ${span(now - alt.last_refresh_at)} ago`);
    if (alt.next_refresh_at) freshness.push(`next in ${span(alt.next_refresh_at - now)}`);
    if (alt.session_expires_at) {
      freshness.push(`sign-in lasts ${span(alt.session_expires_at - now)}`);
    }
  }

  return (
    <div className="codaf-auth-knob" data-testid="terminal-auth-knob" data-state={state}>
      <div className="codaf-auth-knob-row">
        <div className="codaf-auth-knob-toggle" role="radiogroup" aria-label="Terminal auth mode">
          {knob.options.map((o) => {
            const checked = o.id === alt.id ? onAlt : !onAlt;
            const disabled = busy || (o.id === alt.id && state === "unavailable");
            return (
              <button
                key={o.id}
                type="button"
                role="radio"
                aria-checked={checked}
                data-mode={o.id}
                className={checked ? "is-on" : ""}
                disabled={disabled}
                title={
                  o.id === alt.id
                    ? `${o.label}${touchIdSuffix}: ${alt.badge ?? ""}`
                    : `${o.label}${touchIdSuffix}`
                }
                onClick={() => {
                  if (!checked) void onSelect?.(o.id, o.label);
                }}
              >
                {o.label}
              </button>
            );
          })}
        </div>
        {alt.badge && (
          <span className="codaf-auth-knob-badge" data-testid="terminal-auth-knob-badge">
            {alt.badge}
          </span>
        )}
      </div>

      {state === "enabling" && alt.user_code && (
        <p className="codaf-auth-knob-code" data-testid="terminal-auth-knob-code" aria-live="polite">
          {"Open "}
          {link ? (
            <a href={link.toString()} target="_blank" rel="noopener noreferrer">
              {link.host}
            </a>
          ) : (
            <span>{alt.verification_uri}</span>
          )}
          {" and enter "}
          <code>{alt.user_code}</code>
          {alt.code_expires_at ? ` · expires in ${span(alt.code_expires_at - now)}` : ""}
        </p>
      )}

      {freshness.length > 0 && (
        <p className="codaf-auth-knob-detail" data-testid="terminal-auth-knob-freshness">
          {freshness.join(" · ")}
        </p>
      )}

      {state === "unavailable" && alt.detail && (
        <p className="codaf-auth-knob-detail">{alt.detail}</p>
      )}

      {(state === "paused_auth" || alt.can_forget) && (
        <div className="codaf-auth-knob-actions">
          {state === "paused_auth" && (
            <button
              type="button"
              className="btn-primary"
              data-testid="terminal-auth-knob-relogin"
              disabled={busy}
              onClick={() => void onSelect?.(alt.id, alt.label)}
            >
              {`Sign in again${touchIdSuffix}`}
            </button>
          )}
          {alt.can_forget && (
            <button
              type="button"
              className="codaf-auth-knob-forget"
              data-testid="terminal-auth-knob-forget"
              disabled={busy}
              onClick={() => void onForget?.(alt.id, alt.label)}
            >
              {`Forget credential${touchIdSuffix}`}
            </button>
          )}
        </div>
      )}

      {errorLine && (
        <p className="codaf-auth-knob-error" role="alert" data-testid="terminal-auth-knob-error">
          {errorLine}
        </p>
      )}
    </div>
  );
}
