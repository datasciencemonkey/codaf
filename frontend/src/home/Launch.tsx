import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { formatRenewsUntil } from "../auth/SecureCodeSignIn";
import { buildWebAuthnHeader } from "../auth/webauthn";
import { useMotionScope } from "../motion/useMotion";
import {
  handOffToChat,
  peekChatHandoff,
  readLaunchDraft,
  saveLaunchDraft,
  takeChatHandoff,
} from "./handoff";
import { EventDisplay } from "./eventDisplay/EventDisplay";
import { EMPTY_EVENT } from "./eventDisplay/model";
import { fetchInstallStatus, installRows, type InstallStatus } from "./installStatus";
import { clearArrival, fireVertex, peekArrival, PF_EASE, SIGNIN_FLASH_MS } from "./motion";
import { MotionSlot } from "./MotionSlot";
import { PageShell } from "./PageShell";
import { createSecureCodeClient, type SecureCodeClient } from "./secureCodeClient";
import { SignInStep, useSignIn, type SignInView } from "./SignInStep";
import { TRACKS, trackInfo, type Track } from "./tracks";

/**
 * The Launch page (design spec §7): sign in with secure code, pick a validation track, type the
 * first request. Submitting hands the request to the workstation's existing Chat submit path.
 *
 * It is the Home stage with the headline swapped for the sign-in step: the detector, the
 * request field, the vertex button and the chips sit where they sit on Home.
 */

const FIELD_NAME = "What do you want validated?";

function VertexArrow() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M4 12h15M13 5.5 19.5 12 13 18.5" />
    </svg>
  );
}

/** §7.3: each row is a value the backend reported, or it is left out. */
function readoutRows(owner: string | null, view: SignInView): [string, string][] {
  const rows: [string, string][] = [];
  if (owner) rows.push(["Identity", owner]);
  if (view.kind === "signed_in") {
    const reach = view.scopes.filter((s) => s !== "offline_access").join(" ");
    if (reach) rows.push(["Reach", reach]);
    rows.push(["Renews until", formatRenewsUntil(view.renewsUntil, new Date())]);
  } else if (
    view.kind === "signed_out" ||
    view.kind === "starting" ||
    view.kind === "code" ||
    view.kind === "not_enabled" ||
    view.kind === "expired"
  ) {
    rows.push(["Reach", "OBO, limited"], ["Runs", "Need the secure-code sign-in"]);
  }
  return rows;
}

const SIGNED_OUT_KINDS: ReadonlySet<SignInView["kind"]> = new Set([
  "signed_out",
  "starting",
  "code",
  "not_enabled",
  "expired",
]);

export interface LaunchProps {
  /** The secure-code endpoints. Tests pass the fake from secureCodeClient.fake.ts. */
  client?: SecureCodeClient;
  /** `/api/setup/status`'s install fields (#163). Tests pass their own. */
  installStatus?: () => Promise<InstallStatus | null>;
}

export function Launch({ client: given, installStatus = fetchInstallStatus }: LaunchProps) {
  const client = useMemo(() => given ?? createSecureCodeClient(undefined, buildWebAuthnHeader), [given]);
  // A request handed to Chat that never went out (the workstation did not load) comes back here
  const [initial] = useState(() => peekChatHandoff() ?? readLaunchDraft());
  const [text, setText] = useState(initial?.text ?? "");
  const [track, setTrack] = useState<Track | null>(initial ? initial.track : "connected_isv");
  const [owner, setOwner] = useState<string | null>(null);
  const [install, setInstall] = useState<InstallStatus | null>(null);
  const fieldRef = useRef<HTMLInputElement | null>(null);
  const signInButtonRef = useRef<HTMLButtonElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const beamRef = useRef<HTMLFormElement | null>(null);
  const detectorRef = useRef<HTMLDivElement | null>(null);
  const signIn = useSignIn(client, () => fieldRef.current?.focus());
  const { view } = signIn;
  const copyScope = useMotionScope(stageRef);
  // How Home handed over (§9), read once: StrictMode's effect replay plays the same arrival
  const [arrival] = useState(peekArrival);
  const submitTimer = useRef(0);
  // §9: a sign-in that succeeds here (code → signed in, never a status read on load) fills the
  // step circle and flashes the rings. Derived during render, so data-flash lands in the same
  // commit as the filled circle and its 300 ms transition has a change to run on.
  const [seenKind, setSeenKind] = useState(view.kind);
  const [flash, setFlash] = useState(0);
  if (seenKind !== view.kind) {
    setSeenKind(view.kind);
    if (view.kind === "signed_in" && seenKind === "code") setFlash((n) => n + 1);
  }

  // Arriving from Home's vertex: the ring expands, and without a view transition (which
  // cross-fades the whole page) the copy around the fixed stage fades in
  useLayoutEffect(() => {
    if (!arrival) return;
    clearArrival();
    fireVertex(beamRef.current, detectorRef.current);
    if (arrival === "fade") {
      const copy = stageRef.current?.querySelectorAll(".pf-steps, .pf-beam-cap, .pf-under, .pf-readout");
      if (copy?.length) {
        copyScope.play((gsap) =>
          gsap.fromTo(
            copy,
            { opacity: 0 },
            { opacity: 1, duration: 0.2, ease: PF_EASE, clearProps: "opacity" },
          ),
        );
      }
    }
    return () => copyScope.dispose();
  }, [arrival, copyScope]);

  useEffect(() => {
    if (!flash) return;
    const timer = window.setTimeout(() => setFlash(0), SIGNIN_FLASH_MS);
    return () => window.clearTimeout(timer);
  }, [flash]);

  useEffect(() => () => window.clearTimeout(submitTimer.current), []);

  useEffect(() => {
    takeChatHandoff();
  }, []);

  useEffect(() => {
    let live = true;
    void client.identity().then((name) => live && setOwner(name));
    return () => {
      live = false;
    };
  }, [client]);

  // §7.3: the Sandboxes row depends on the secure-code sign-in, so read the install status once
  // the sign-in state is known and again whenever it flips
  const signedInNow = view.kind === "signed_in";
  const known = view.kind !== "loading";
  useEffect(() => {
    if (!known) return;
    let live = true;
    void installStatus().then((status) => live && setInstall(status));
    return () => {
      live = false;
    };
  }, [installStatus, known, signedInNow]);

  // §7.4: focus lands in the field when signed in and on the sign-in button when not, once the
  // status is known
  const settled = view.kind !== "loading";
  useEffect(() => {
    if (!settled) return;
    const signedIn = view.kind === "signed_in";
    (signedIn ? fieldRef.current : signInButtonRef.current ?? fieldRef.current)?.focus();
    // Only the first settled status moves focus; later changes leave it where the owner put it
  }, [settled]);

  // Keep the draft in step, so a reload of #launch keeps what the owner typed
  useEffect(() => saveLaunchDraft({ text, track }), [text, track]);

  // §7.1: the detector is empty until there is something true to show; only the quadrant moves
  const model = useMemo(() => ({ ...EMPTY_EVENT, track }), [track]);
  const placeholder = trackInfo(track)?.placeholder ?? FIELD_NAME;
  const hasText = text.trim().length > 0;
  const signedOut = SIGNED_OUT_KINDS.has(view.kind);
  const rows = [...readoutRows(owner, view), ...installRows(install)];

  return (
    <PageShell page="launch">
      <div ref={stageRef} className="pf-stage pf-stage-launch" data-flash={flash ? "signin" : undefined}>
        <div className="pf-steps">
          <SignInStep signIn={signIn} buttonRef={signInButtonRef} />
        </div>

        <div className="pf-label pf-beam-cap">
          <span className="pf-num">2 · </span>Your request
        </div>
        <form
          ref={beamRef}
          className="pf-beam"
          onSubmit={(e) => {
            e.preventDefault();
            if (!hasText || submitTimer.current) return;
            // §9: the vertex ring expands, then the workstation appears (at once under reduced
            // motion)
            const wait = fireVertex(beamRef.current, detectorRef.current);
            const request = { text, track };
            if (!wait) handOffToChat(request);
            else submitTimer.current = window.setTimeout(() => handOffToChat(request), wait);
          }}
        >
          <label className={hasText ? "pf-field has-text" : "pf-field"}>
            <input
              ref={fieldRef}
              className="pf-field-input"
              aria-label={FIELD_NAME}
              placeholder={placeholder}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          </label>
          <MotionSlot name="vertex" inputs={{ armed: hasText }}>
            <button type="submit" className="pf-vertex" aria-label="Launch the agent" disabled={!hasText}>
              <VertexArrow />
            </button>
          </MotionSlot>
        </form>
        <div className="pf-vertex-label" aria-hidden="true">
          Launch the agent
        </div>
        <div className="pf-under">
          <div className="pf-chips" role="group" aria-label="Validation track">
            {[...TRACKS.map((t) => ({ id: t.id as Track | null, label: t.label })), { id: null, label: "Not sure yet" }].map(
              (chip) => (
                <button
                  key={chip.label}
                  type="button"
                  className="pf-chip"
                  aria-pressed={chip.id === track}
                  onClick={() => setTrack(chip.id)}
                >
                  {chip.label}
                </button>
              )
            )}
          </div>
          {signedOut && <p className="pf-hint">You can chat now. Starting a run needs the secure-code sign-in.</p>}
        </div>

        {/* Ring 1 pulses while a sign-in code is issued (§7.2) */}
        <div
          ref={detectorRef}
          className="pf-stage-detector"
          data-track={track ?? "none"}
          data-pulse={view.kind === "code" ? "ring-1" : undefined}
        >
          <EventDisplay model={model} />
        </div>

        {rows.length > 0 && (
          <table className="pf-readout pf-readout-launch">
            <caption className="pf-label">This install</caption>
            <tbody>
              {rows.map(([name, value]) => (
                <tr key={name}>
                  <td>{name}</td>
                  <td>
                    {/* A value wraps at its " · " separators first, never inside a part such as
                        the judge's score bands */}
                    {value.split(" · ").map((part, i, parts) => (
                      <Fragment key={i}>
                        {i > 0 && " "}
                        <span className="pf-keep">{i < parts.length - 1 ? `${part} ·` : part}</span>
                      </Fragment>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </PageShell>
  );
}
