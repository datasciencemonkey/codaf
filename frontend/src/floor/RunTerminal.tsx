import { createContext, useContext, useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { RunView } from "../api/types";
import { CloseIcon, TerminalIcon } from "../components/Icons";
import { useRunTerminal } from "../state/useRunTerminal";
import { OutLink, safeUrl } from "./RunLinks";
import { bayLabel } from "./runsModel";
import { nextSteps, PHASE_COPY, sshCommand, terminalSource, type NextStep } from "./terminalModel";
import { loadXtermScreen, type TerminalScreen } from "./terminalScreen";
import "./terminal.styles.css";

/**
 * Open terminal on a run (#349; design 2026-12-23 "UX"): the worker's own pane, view-only, at the
 * pane's size with the font scaled to fit. The bar says what it is watching and offers Open in
 * Omni and Copy SSH command; in a shared Sandbox it says who else can reach the session; every
 * other state names its cause and a next step over the screen. Hidden while the app's flag is
 * off (the session's `run_terminal`), and for a run with no Omni worker.
 */

export interface RunTerminalFlag {
  /** Open terminal is on for this app. */
  enabled: boolean;
  /** The Floor's own sign-in (the Next line's), for a sign-in that ended. */
  onSignIn?: () => void;
}

/** Set once by the Floor from the session; every focused bay reads it. */
export const RunTerminalContext = createContext<RunTerminalFlag>({ enabled: false });

/** The design's words for a Sandbox other runs share (#315). */
export const SHARED_NOTICE = "Other runs' agents can see and type into this session. Never type secrets.";

const BROKEN = { word: "Not watching", text: "The terminal's screen didn't load. Reload the page to try again.", next: ["close"] } as const;

const STEP_LABEL: Record<Exclude<NextStep, "auto" | "omni">, string> = {
  retry: "Try again",
  results: "See results",
  rerun: "Re-run",
  signIn: "Sign in",
  close: "Close the terminal",
};

function ModeMark({ live }: { live: boolean }) {
  return (
    <svg className="fp-term-mark" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false" data-live={live || undefined}>
      <circle cx="5" cy="5" r="4" fill="none" stroke="currentColor" strokeWidth="1.25" />
      {live && <circle cx="5" cy="5" r="2" fill="currentColor" />}
    </svg>
  );
}

/** "Copy SSH command": on the clipboard, or shown to select where the browser won't allow that. */
function CopySsh({ command }: { command: string }) {
  const [said, setSaid] = useState<"copied" | "shown" | null>(null);
  useEffect(() => {
    if (said !== "copied") return;
    const t = window.setTimeout(() => setSaid(null), 2500);
    return () => window.clearTimeout(t);
  }, [said]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(command);
      setSaid("copied");
    } catch {
      setSaid("shown");
    }
  };
  return (
    <span className="fp-term-ssh">
      <button type="button" className="fp-run-action" onClick={() => void copy()}>
        {said === "copied" ? "Copied" : "Copy SSH command"}
      </button>
      {said === "shown" && <code className="fp-term-cmd">{command}</code>}
    </span>
  );
}

/** A link the worker printed: its real host first, opened only on the owner's say, never here. */
function LinkPrompt({ url, onDone }: { url: URL; onDone: () => void }) {
  return (
    <div className="fp-term-link" role="group" aria-label="Open a link from the worker's screen?">
      <p>
        {"Open a link from the worker's screen? It goes to "}
        <strong>{url.host}</strong>
        <code className="fp-term-cmd">{url.href}</code>
      </p>
      <button
        type="button"
        className="fp-run-action"
        onClick={() => {
          window.open(url.href, "_blank", "noopener,noreferrer");
          onDone();
        }}
      >
        Open link
      </button>
      <button type="button" className="fp-run-action" onClick={onDone}>
        Cancel
      </button>
    </div>
  );
}

export function RunTerminal({
  run,
  allowedHosts,
  onClose,
  onResults,
  onRetry,
}: {
  run: RunView;
  allowedHosts: readonly string[];
  onClose(): void;
  /** Show the run's results (the bay's own outcome), when it has some. */
  onResults?: () => void;
  /** Re-run it (the bay's Try again), when the run offers that. */
  onRetry?: () => void;
}) {
  const { onSignIn } = useContext(RunTerminalContext);
  const t = useRunTerminal(run.run_id, terminalSource(run));
  const host = useRef<HTMLDivElement | null>(null);
  const screen = useRef<TerminalScreen | null>(null);
  const [link, setLink] = useState<URL | null>(null);
  // The screen's chunk didn't load (an old page after a redeploy): say so, never a blank screen
  const [broken, setBroken] = useState(false);
  const { attach, cols, rows } = t;

  // One screen for the panel's life; it gets the stream from the last seed on
  useEffect(() => {
    let gone = false;
    let detach = () => {};
    loadXtermScreen(host.current!, { cols, rows, onLink: setLink }).then(
      (s) => {
        if (gone) return s.dispose();
        screen.current = s;
        detach = attach(s);
        s.fit(host.current?.clientWidth ?? 0);
      },
      () => setBroken(true)
    );
    return () => {
      gone = true;
      detach();
      screen.current?.dispose();
      screen.current = null;
    };
    // Made once: later sizes reach the screen through the stream, not by making a new one
  }, [attach]);

  // The font follows the width it has and the pane's columns; the pane is never resized
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const fit = () => screen.current?.fit(el.clientWidth);
    fit();
    if (typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(fit);
    watch.observe(el);
    return () => watch.disconnect();
  }, [cols, rows]);

  const copy = broken ? BROKEN : PHASE_COPY[t.phase];
  const omni = safeUrl(run.omni_session?.url, allowedHosts);
  const ssh = sshCommand(t.hello?.sandboxId);
  const shared = run.sandbox?.reusable === true || t.hello?.shared === true;
  const available = new Set<NextStep>();
  if (omni) available.add("omni");
  if (onResults) available.add("results");
  if (onRetry && run.can_retry) available.add("rerun");
  if (onSignIn) available.add("signIn");
  const steps: readonly NextStep[] = broken ? ["close"] : copy.text ? nextSteps(t.phase, available) : [];
  const act: Record<Exclude<NextStep, "auto" | "omni">, () => void> = {
    retry: t.retry,
    results: () => onResults?.(),
    rerun: () => onRetry?.(),
    signIn: () => onSignIn?.(),
    close: onClose,
  };
  const watching = t.phase === "watching" && !broken;
  const n = bayLabel(run.seq);

  // Escape closes the panel, not the bay around it
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    e.stopPropagation();
    onClose();
  };

  return (
    <section className="fp-term" aria-label={`Terminal, run ${n}`} data-phase={t.phase} tabIndex={-1} onKeyDown={onKey}>
      <div className="fp-term-bar">
        <span className="fp-term-mode">
          <ModeMark live={watching} />
          <span>{copy.word}</span>
          {watching && <span className="fp-term-size">{`${cols}×${rows}`}</span>}
          {watching && t.hello?.path === "sandbox_bridge" && <span className="fp-term-size">Pane resolved inside the Sandbox</span>}
        </span>
        <span className="fp-term-tools">
          {/* Once: here, unless the state over the screen offers it as its next step */}
          {omni && !steps.includes("omni") && <OutLink href={omni}>Open in Omni</OutLink>}
          {ssh && <CopySsh command={ssh} />}
          <button type="button" className="fp-icon-btn" aria-label={`Close the terminal, run ${n}`} onClick={onClose}>
            <CloseIcon size={14} />
          </button>
        </span>
      </div>
      {shared && (
        <p className="fp-term-notice" role="note">
          <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
            <path d="M6 1.5 11 10.5H1Z M6 5v2.5 M6 9v.01" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinejoin="round" />
          </svg>
          {SHARED_NOTICE}
        </p>
      )}
      <div className="fp-term-view" data-dim={!watching || undefined}>
        <div className="fp-term-screen" ref={host} role="group" aria-label={`Run ${n}'s worker screen, view-only`} />
        {copy.text && (
          <div className="fp-term-state">
            <p>{copy.text}</p>
            {steps.some((s) => s !== "auto") && (
              <p className="fp-term-steps">
                {steps.map((s) =>
                  s === "auto" ? null : s === "omni" ? (
                    omni && <OutLink key={s} href={omni} className="fp-run-link">{"Open in Omni"}</OutLink>
                  ) : (
                    <button key={s} type="button" className="fp-run-action" onClick={act[s]}>
                      {s === "retry" && t.phase === "paused" ? "Watch again" : STEP_LABEL[s]}
                    </button>
                  )
                )}
              </p>
            )}
          </div>
        )}
      </div>
      {link && <LinkPrompt url={link} onDone={() => setLink(null)} />}
      <p className="fp-visually-hidden" role="status">
        {copy.text ?? `${copy.word}, run ${n}`}
      </p>
    </section>
  );
}

/**
 * "Open terminal" on a focused bay, and the panel once open; nothing while the flag is off or
 * the run has no worker pane. Closing gives focus back to the button.
 */
export function RunTerminalSlot({ run, allowedHosts, onRetry }: { run: RunView; allowedHosts: readonly string[]; onRetry?: () => void }) {
  const { enabled } = useContext(RunTerminalContext);
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement | null>(null);
  const was = useRef(false);
  const source = terminalSource(run);
  const offered = enabled && (source === "ready" || source === "waiting");
  useEffect(() => {
    if (open) panel.current?.querySelector<HTMLElement>(".fp-term")?.focus({ preventScroll: true });
    else if (was.current) button.current?.focus();
    was.current = open;
  }, [open]);
  if (!enabled || (!open && !offered)) return null;
  const n = bayLabel(run.seq);
  const results = () => {
    const el = panel.current?.closest(".fp-detail")?.querySelector<HTMLElement>(".fp-detail-results");
    setOpen(false);
    el?.scrollIntoView?.({ block: "nearest" });
  };
  const hasResults = Boolean(run.outcome.summary || run.outcome.reason || run.pr || run.evidence);
  return open ? (
    <div ref={panel}>
      <RunTerminal run={run} allowedHosts={allowedHosts} onClose={() => setOpen(false)} onResults={hasResults ? results : undefined} onRetry={onRetry} />
    </div>
  ) : (
    <p className="fp-term-open">
      <button ref={button} type="button" className="fp-run-action" aria-label={`Open terminal: run ${n}, view-only`} onClick={() => setOpen(true)}>
        <TerminalIcon size={14} />
        Open terminal
      </button>
    </p>
  );
}
