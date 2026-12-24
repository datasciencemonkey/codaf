import { createContext, useContext, useEffect, useId, useRef, useState, type KeyboardEvent, type RefObject } from "react";
import type { TerminalControl } from "../api/runTerminal";
import type { RunView } from "../api/types";
import { CloseIcon, TerminalIcon } from "../components/Icons";
import { PANE, useRunTerminal } from "../state/useRunTerminal";
import { OutLink, safeUrl } from "./RunLinks";
import { bayLabel } from "./runsModel";
import { CONTROL_COPY, nextSteps, PHASE_COPY, sshCommandOf, TURN_WORD, type ControlSaid, type NextStep } from "./terminalModel";
import { loadXtermScreen, type TerminalScreen } from "./terminalScreen";
import "./terminal.styles.css";
import "./terminalControl.styles.css";

/**
 * Open terminal on a run (#349; design 2026-12-23 "UX"): the worker's own pane, view-only, at the
 * pane's size with the font scaled to fit. The bar says what it is watching and offers Open in
 * Omni and Copy SSH command; in a shared Sandbox it says who else can reach the session; every
 * other state names its cause and a next step over the screen. Offered only where the run view
 * offers it (`RunView.terminal`, null while the app's flag is off).
 *
 * Take control (#350; design "UX", owner decisions 2 and 3): offered only while the socket's
 * newest `terminal_control` says a ticket would be granted, else its plain reason. It says what
 * it means first (input waits mid-turn, Esc interrupts, `!` isn't guarded), then an amber banner
 * "You're in control" with Hand back; held input with Discard; a Ctrl-C asks first; a `!` line
 * brings the guardrails warning; a shared Sandbox keeps its notice; losing control says why.
 */

type Offer = NonNullable<RunView["terminal"]>;

export interface RunTerminalHandlers {
  /** The Floor's own secure-code sign-in (the Next line's), for a sign-in that ended. */
  onSignIn?: () => void;
  /** The session's CSRF token, for Take control's ticket POST (#350). */
  csrfToken?: string;
}

/** Set once by the Floor; every focused bay reads it. */
export const RunTerminalContext = createContext<RunTerminalHandlers>({});

/** The design's words for a Sandbox other runs share (#315). */
export const SHARED_NOTICE = "Other runs' agents can see and type into this session. Never type secrets.";

const BROKEN = { word: "Not watching", text: "The terminal's screen didn't load. Reload the page to try again." };

const STEP_LABEL: Record<Exclude<NextStep, "auto" | "omni">, string> = {
  retry: "Try again",
  results: "See results",
  rerun: "Re-run",
  signIn: "Sign in",
  reload: "Reload the page",
  close: "Close the terminal",
};

function ModeMark({ live, control = false }: { live: boolean; control?: boolean }) {
  // In control: a filled diamond (the owner's hands on it), never the watching ring
  if (control) {
    return (
      <svg className="fp-term-mark" data-control="" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
        <path d="M5 0.75 9.25 5 5 9.25 0.75 5Z" fill="currentColor" />
      </svg>
    );
  }
  return (
    <svg className="fp-term-mark" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true" focusable="false">
      <circle cx="5" cy="5" r="4" fill="none" stroke="currentColor" strokeWidth="1.25" />
      {live && <circle cx="5" cy="5" r="2" fill="currentColor" />}
    </svg>
  );
}

/** The caution triangle, beside the words it marks: never colour alone. */
function Caution() {
  return (
    <svg className="fp-term-caution" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
      <path d="M6 1.5 11 10.5H1Z M6 5v2.5 M6 9v.01" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinejoin="round" />
    </svg>
  );
}

/** What Take control means, before the owner says yes (design "UX": the explainer); Cancel first. */
function TakeControlAsk({ n, shared, onTake, onCancel }: { n: string; shared: boolean; onTake(): void; onCancel(): void }) {
  const no = useRef<HTMLButtonElement | null>(null);
  const title = useId();
  useEffect(() => {
    no.current?.focus();
  }, []);
  return (
    <div className="fp-term-ask" role="group" aria-labelledby={title}>
      <p id={title} className="fp-term-ask-title">{`Take control of run ${n}'s worker?`}</p>
      <ul className="fp-term-ask-list">
        <li>{CONTROL_COPY.explain}</li>
        <li>If it's mid-turn, what you type waits and is sent when the worker finishes.</li>
        <li>
          <Caution />
          {`Lines that start with ! run in its shell. ${CONTROL_COPY.unguarded}`}
        </li>
        {shared && (
          <li>
            <Caution />
            {CONTROL_COPY.sharedInControl}
          </li>
        )}
      </ul>
      <p className="fp-term-steps">
        <button type="button" className="fp-run-action" data-lift="" onClick={onTake}>
          Take control
        </button>
        <button ref={no} type="button" className="fp-run-action" onClick={onCancel}>
          Cancel
        </button>
      </p>
    </div>
  );
}

/** The amber banner while the owner types (design "UX"): what it means, the turn, Hand back. */
function ControlBanner({
  n,
  control,
  unguarded,
  onHandBack,
  handBack,
}: {
  n: string;
  control: TerminalControl;
  unguarded: boolean;
  onHandBack(): void;
  /** Where F6 in the screen puts the keyboard. */
  handBack: RefObject<HTMLButtonElement | null>;
}) {
  const turn = TURN_WORD[control.turn];
  const minutes = control.idleDropSeconds ? Math.max(1, Math.round(control.idleDropSeconds / 60)) : null;
  return (
    <div className="fp-term-control" role="group" aria-label={`In control, run ${n}`}>
      <div className="fp-term-control-text">
        <p className="fp-term-control-head">
          <strong>{CONTROL_COPY.inControl}</strong>
          {turn && (
            <span className="fp-term-turn" data-turn={control.turn}>
              {turn}
            </span>
          )}
        </p>
        <p>
          {CONTROL_COPY.explain}
          {minutes !== null && ` It goes back to view after ${minutes} min without typing.`}
        </p>
        {unguarded && (
          <p className="fp-term-bang">
            <Caution />
            {CONTROL_COPY.unguarded}
          </p>
        )}
      </div>
      <button ref={handBack} type="button" className="fp-run-action" data-lift="" onClick={onHandBack}>
        Hand back
      </button>
    </div>
  );
}

/**
 * Held while the worker is mid-turn: shown as typed (Enter as ⏎), the newest keys kept in view
 * when it is long (cut at its start), sent when the turn ends.
 */
function HeldInput({ control, onDiscard }: { control: TerminalControl; onDiscard(): void }) {
  const text = (control.heldPreview ?? "").replace(/\r\n?|\n/g, " ⏎ ").trim();
  const box = useRef<HTMLDivElement | null>(null);
  // Under the pane's composer, where the owner is typing: brought into view once, when it appears
  // A block body: a scroll may return a promise, and an effect must return nothing but a cleanup
  useEffect(() => {
    box.current?.scrollIntoView?.({ block: "nearest" });
  }, []);
  return (
    <div ref={box} className="fp-term-held" role="group" aria-label="Held input">
      <span className="fp-term-held-word">{CONTROL_COPY.held}</span>
      {text ? (
        <code className="fp-term-held-text">
          <bdi dir="ltr">{text}</bdi>
        </code>
      ) : (
        <span className="fp-term-held-text">{`${control.heldBytes} bytes`}</span>
      )}
      <button type="button" className="fp-run-action" onClick={onDiscard}>
        Discard
      </button>
    </div>
  );
}

/** The Ctrl-C guard: asked first, the safe answer focused, Escape is no. */
function InterruptConfirm({ message, onAnswer }: { message: string | null; onAnswer(send: boolean): void }) {
  const no = useRef<HTMLButtonElement | null>(null);
  const title = useId();
  const body = useId();
  useEffect(() => {
    no.current?.focus();
  }, []);
  return (
    <div className="fp-term-confirm" role="alertdialog" aria-modal="false" aria-labelledby={title} aria-describedby={body}>
      <p id={title} className="fp-term-confirm-title">
        Send Ctrl-C to the worker?
      </p>
      <p id={body}>{message ?? CONTROL_COPY.confirm}</p>
      <p className="fp-term-steps">
        <button type="button" className="fp-run-action" data-lift="" onClick={() => onAnswer(true)}>
          Send Ctrl-C
        </button>
        <button ref={no} type="button" className="fp-run-action" onClick={() => onAnswer(false)}>
          Don't send
        </button>
      </p>
    </div>
  );
}

/** What just happened to control, said once beside the screen until dismissed. */
function ControlLine({ said, onDismiss }: { said: ControlSaid; onDismiss(): void }) {
  return (
    <p className="fp-term-said" data-tone={said.tone}>
      {said.tone === "warn" && <Caution />}
      <span data-testid="term-said">{said.text}</span>
      <button type="button" className="fp-icon-btn" aria-label="Dismiss" onClick={onDismiss}>
        <CloseIcon size={12} />
      </button>
    </p>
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
  offer,
  allowedHosts,
  onClose,
  onResults,
  onRetry,
}: {
  run: RunView;
  offer: Offer;
  allowedHosts: readonly string[];
  onClose(): void;
  /** Show the run's results (the bay's own outcome), when it has some. */
  onResults?: () => void;
  /** Re-run it (the bay's Try again), when the run offers that. */
  onRetry?: () => void;
}) {
  const { onSignIn, csrfToken = "" } = useContext(RunTerminalContext);
  // The screen's chunk didn't load (an old page after a redeploy): say so, never a blank screen,
  // and hold no relay slot meanwhile
  const [broken, setBroken] = useState(false);
  const t = useRunTerminal(run.run_id, !broken);
  const host = useRef<HTMLDivElement | null>(null);
  const screen = useRef<TerminalScreen | null>(null);
  const [link, setLink] = useState<URL | null>(null);
  const [ready, setReady] = useState(false);
  const [asking, setAsking] = useState(false);
  const takeButton = useRef<HTMLButtonElement | null>(null);
  const handBack = useRef<HTMLButtonElement | null>(null);
  const section = useRef<HTMLElement | null>(null);
  // The keyboard moves on its own only while it is the panel's (or nobody's): never out of a
  // field the owner is typing in elsewhere, so no keys go to the worker by surprise
  const ours = () => {
    const at = document.activeElement;
    return !at || at === document.body || Boolean(section.current?.contains(at));
  };
  const { attach } = t;

  // One screen for the panel's life; it gets the stream from the last attach on
  useEffect(() => {
    let gone = false;
    let detach = () => {};
    loadXtermScreen(host.current!, { ...PANE, onLink: setLink, onLeave: () => handBack.current?.focus() }).then(
      (s) => {
        if (gone) return s.dispose();
        screen.current = s;
        detach = attach(s);
        s.fit(host.current?.clientWidth ?? 0);
        setReady(true);
      },
      () => setBroken(true)
    );
    return () => {
      gone = true;
      detach();
      screen.current?.dispose();
      screen.current = null;
    };
  }, [attach]);

  // The font follows the width it has; the pane itself is never resized
  useEffect(() => {
    const el = host.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => screen.current?.fit(el.clientWidth));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const watching = t.phase === "watching" && !broken;
  const control = watching ? t.control : null;
  const inControl = control?.mode === "control";
  const confirming = inControl && control.pendingConfirm === "interrupt";
  const { type: typeKeys } = t;

  // The owner's keys reach the pane only in control, and the screen has the keyboard then
  useEffect(() => {
    const s = screen.current;
    if (!s || !ready) return;
    s.input(inControl ? typeKeys : null);
    if (inControl && ours()) s.focus();
  }, [ready, inControl, typeKeys]);

  // Back to typing once the Ctrl-C is answered
  const wasConfirming = useRef(false);
  useEffect(() => {
    if (wasConfirming.current && !confirming && inControl && ours()) screen.current?.focus();
    wasConfirming.current = confirming;
  }, [confirming, inControl]);

  // Control handed back, ended or refused: the keyboard goes back to Take control (or the panel)
  const busy = inControl || t.taking;
  const wasBusy = useRef(false);
  useEffect(() => {
    if (wasBusy.current && !busy && ours()) (takeButton.current ?? section.current)?.focus({ preventScroll: true });
    wasBusy.current = busy;
  }, [busy]);

  const copy = broken ? BROKEN : { ...PHASE_COPY[t.phase], text: t.reason ?? PHASE_COPY[t.phase].text };
  const omni = safeUrl(run.omni_session?.url, allowedHosts);
  const ssh = sshCommandOf(run);
  // The socket's newest control frame has the Sandbox's sharing too (no terminal_state in control)
  const shared = offer.shared_sandbox || t.opened?.sharedSandbox === true || t.control?.sharedSandbox === true;
  // Which path reached the pane: the frame once attached, the view's guess before
  const direct = t.opened ? t.opened.source === "sandbox_bridge" : offer.path === "direct";
  const available = new Set<NextStep>();
  if (omni) available.add("omni");
  if (onResults) available.add("results");
  if (onRetry && run.can_retry) available.add("rerun");
  if (onSignIn) available.add("signIn");
  const steps: readonly NextStep[] = broken ? ["reload", "close"] : copy.text ? nextSteps(t.phase, available) : [];
  const act: Record<Exclude<NextStep, "auto" | "omni">, () => void> = {
    retry: t.retry,
    results: () => onResults?.(),
    rerun: () => onRetry?.(),
    signIn: () => onSignIn?.(),
    reload: () => window.location.reload(),
    close: onClose,
  };
  const n = bayLabel(run.seq);
  // Take control: the socket's newest frame decides; before it is in, the run view's reason
  const canTake = !inControl && control?.mode === "view" && control.canTakeControl;
  // The explainer is for this offer only: it never comes back on its own
  useEffect(() => {
    if (!canTake) setAsking(false);
  }, [canTake]);
  const blockedWhy = watching && !inControl && !canTake ? (control ? control.blockedReason : offer.control_blocked_reason) : null;

  const take = () => {
    setAsking(false);
    void t.takeControl(csrfToken);
  };
  const cancelAsk = () => {
    setAsking(false);
    takeButton.current?.focus();
  };

  // Escape closes the panel, not the bay around it. In control it is the worker's (the
  // interrupt) inside the screen, and elsewhere goes back to typing; it answers no to Ctrl-C
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    e.stopPropagation();
    if (confirming) return t.answerInterrupt(false);
    if (asking) return cancelAsk();
    if (inControl) {
      if (!host.current?.contains(e.target as Node)) screen.current?.focus();
      return;
    }
    onClose();
  };

  // Said once in the panel's live region: the Ctrl-C question, held input, what just happened
  const announce = confirming
    ? "Send Ctrl-C to the worker?"
    : inControl && control.heldBytes > 0
      ? CONTROL_COPY.held
      : (t.said?.text ??
        (inControl
          ? t.unguarded
            ? CONTROL_COPY.unguarded
            : `${CONTROL_COPY.inControl} of run ${n}'s worker`
          : (copy.text ?? `${copy.word}, run ${n}`)));

  return (
    <section
      ref={section}
      className="fp-term"
      aria-label={`Terminal, run ${n}`}
      data-phase={t.phase}
      data-control={inControl || undefined}
      tabIndex={-1}
      onKeyDown={onKey}
    >
      <div className="fp-term-bar">
        <span className="fp-term-mode">
          <ModeMark live={watching} control={inControl} />
          <span>{inControl ? "In control" : copy.word}</span>
          {watching && <span className="fp-term-size">{`${PANE.cols}×${PANE.rows}`}</span>}
          {direct && <span className="fp-term-size">Pane resolved inside the Sandbox</span>}
        </span>
        <span className="fp-term-tools">
          {(canTake || t.taking) && !inControl && (
            <button
              ref={takeButton}
              type="button"
              className="fp-run-action"
              data-lift=""
              aria-expanded={asking}
              disabled={t.taking}
              onClick={() => setAsking((a) => !a)}
            >
              {t.taking ? "Taking control…" : "Take control"}
            </button>
          )}
          {/* Once: here, unless the state over the screen offers it as its next step */}
          {omni && !steps.includes("omni") && <OutLink href={omni}>Open in Omni</OutLink>}
          {ssh && <CopySsh command={ssh} />}
          <button type="button" className="fp-icon-btn" aria-label={`Close the terminal, run ${n}`} onClick={onClose}>
            <CloseIcon size={14} />
          </button>
        </span>
      </div>
      {blockedWhy && <p className="fp-term-why">{blockedWhy}</p>}
      {asking && canTake && <TakeControlAsk n={n} shared={shared} onTake={take} onCancel={cancelAsk} />}
      {inControl && <ControlBanner n={n} control={control} unguarded={t.unguarded} onHandBack={t.handBack} handBack={handBack} />}
      {shared && (
        <p className="fp-term-notice" role="note">
          <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
            <path d="M6 1.5 11 10.5H1Z M6 5v2.5 M6 9v.01" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinejoin="round" />
          </svg>
          {inControl ? CONTROL_COPY.sharedInControl : SHARED_NOTICE}
        </p>
      )}
      {t.said && <ControlLine said={t.said} onDismiss={t.dismissSaid} />}
      <div className="fp-term-view" data-dim={!watching || undefined} data-blank={!t.opened || broken || undefined}>
        <div
          className="fp-term-screen"
          ref={host}
          role="group"
          aria-label={inControl ? `Run ${n}'s worker screen, in control` : `Run ${n}'s worker screen, view-only`}
        />
        {inControl && control.heldBytes > 0 && (
          <HeldInput
            control={control}
            onDiscard={() => {
              t.discardHeld();
              screen.current?.focus();
            }}
          />
        )}
        {confirming && <InterruptConfirm message={control.message} onAnswer={t.answerInterrupt} />}
        {copy.text && (
          <div className="fp-term-state">
            <p>{copy.text}</p>
            {steps.some((s) => s !== "auto") && (
              <p className="fp-term-steps">
                {steps.map((s) =>
                  s === "auto" ? null : s === "omni" ? (
                    omni && (
                      <OutLink key={s} href={omni}>
                        Open in Omni
                      </OutLink>
                    )
                  ) : (
                    <button key={s} type="button" className="fp-run-action" onClick={act[s]}>
                      {s === "retry" && (t.phase === "paused" || t.phase === "exited") ? "Watch again" : STEP_LABEL[s]}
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
        {announce}
      </p>
    </section>
  );
}

/**
 * "Open terminal" on a focused bay, and the panel once open. Nothing when the run view offers no
 * terminal; the backend's reason beside a disabled button when it can't open now. Closing gives
 * focus back to the button.
 */
export function RunTerminalSlot({ run, allowedHosts, onRetry }: { run: RunView; allowedHosts: readonly string[]; onRetry?: () => void }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement | null>(null);
  const was = useRef(false);
  const why = useId();
  // An open panel stays while the run moves on (closed, Sandbox gone): it says so itself
  const last = useRef(run.terminal);
  if (run.terminal) last.current = run.terminal;
  const offer = open ? last.current : run.terminal;
  useEffect(() => {
    if (open) panel.current?.querySelector<HTMLElement>(".fp-term")?.focus({ preventScroll: true });
    else if (was.current) button.current?.focus();
    was.current = open;
  }, [open]);
  if (!offer) return null;
  const n = bayLabel(run.seq);
  const results = () => {
    const el = panel.current?.closest(".fp-detail")?.querySelector<HTMLElement>(".fp-detail-results");
    setOpen(false);
    el?.scrollIntoView?.({ block: "nearest" });
  };
  const hasResults = Boolean(run.outcome.summary || run.outcome.reason || run.pr || run.evidence);
  if (open) {
    return (
      <div ref={panel}>
        <RunTerminal
          run={run}
          offer={offer}
          allowedHosts={allowedHosts}
          onClose={() => setOpen(false)}
          onResults={hasResults ? results : undefined}
          onRetry={onRetry}
        />
      </div>
    );
  }
  const blocked = offer.can_open ? null : (offer.blocked_reason ?? "The terminal can't open right now.");
  return (
    <p className="fp-term-open">
      <button
        ref={button}
        type="button"
        className="fp-run-action"
        aria-label={`Open terminal: run ${n}, view-only`}
        aria-describedby={blocked ? why : undefined}
        disabled={blocked !== null}
        onClick={() => setOpen(true)}
      >
        <TerminalIcon size={14} />
        Open terminal
      </button>
      {blocked && (
        <span id={why} className="fp-muted">
          {blocked}
        </span>
      )}
    </p>
  );
}
